import {pushApi,pushTick} from './push-server.mjs';
import cover from './netlify/functions/cover.mjs';
const norm=s=>String(s||'').normalize('NFKD').replace(/[\u0300-\u036f]/g,'').toLowerCase().replace(/[^\p{L}\p{N}]/gu,'');
const reply=(d,status=200)=>Response.json(d,{status,headers:{'Cache-Control':'no-store'}});
// Public release metadata only. Tokens, playlists and artist labels stay per user.
const artistKey=id=>'spotify:albums:NO:v1:'+id;
const pauseKey='spotify:retry-until';
function top25(rows) {
  return [...new Map(rows.map(x=>[x.collectionId,x])).values()]
    .sort((a,b)=>b.releaseDate.localeCompare(a.releaseDate)).slice(0,25);
}
function retryTime(header) {
  const seconds=Number(header);
  const until=Number.isFinite(seconds)?Date.now()+seconds*1000:Date.parse(header);
  return Math.max(Date.now()+60000,until||0);
}
async function spotifyRequest(kv,state,url,options) {
  const response=await fetch(url,{...options,signal:AbortSignal.timeout(8000)});
  if(response.status===429) {
    state.retryAt=retryTime(response.headers.get('Retry-After'));
    state.lastError='Spotify rate limit';
    await kv.put(pauseKey,String(state.retryAt));
  }
  return response;
}
async function access(kv,state) {
  if(state.accessToken && state.expires>Date.now()+60000)return true;
  const response=await spotifyRequest(kv,state,'https://accounts.spotify.com/api/token',{
    method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({grant_type:'refresh_token',refresh_token:state.refreshToken,client_id:'4d559d8a313b435faa631ce49e02d624'})
  });
  if(response.status===429)return false;
  if([400,401,403].includes(response.status)) {
    state.needsLogin=true;
    state.lastError='Koble til Spotify på nytt';
    return false;
  }
  if(!response.ok)throw Error('Spotify token HTTP '+response.status);
  const d=await response.json();
  if(!d.access_token)throw Error('Missing token');
  state.accessToken=d.access_token;
  state.refreshToken=d.refresh_token||state.refreshToken;
  state.expires=Date.now()+d.expires_in*1000;
  return true;
}
async function processArtists(kv,state,day) {
  delete state.alias;
  state.requested=false;
  state.retryAt=0;
  state.lastError=null;
  const job=state.job??={cursor:0,rows:[],day,failed:0};
  const stamps=state.artistDays??={};
  // Freeze order for this pass. Keep the cursor from earlier worker versions.
  job.order??=state.artists.map((_,i)=>i).slice(job.cursor)
    .sort((i,j)=>(stamps[state.artists[i].spotifyId]||'').localeCompare(stamps[state.artists[j].spotifyId]||''));
  let remaining=5;
  for(let n=0;n<12 && job.order.length;n++) {
    const artist=state.artists[job.order[0]], id=artist.spotifyId;
    let data=await kv.get(artistKey(id),'json');
    if(!data || data.day<day) {
      if(!remaining)break;
      try {
        if(!await access(kv,state))break;
      } catch {
        state.lastError='Midlertidig feil ved Spotify-innlogging. Prøver igjen.';
        break;
      }
      remaining--;
      try {
        const url=new URL('https://api.spotify.com/v1/artists/'+id+'/albums');
        url.search=new URLSearchParams({include_groups:'album,single',limit:'10',market:'NO'});
        const res=await spotifyRequest(kv,state,url,{headers:{Authorization:'Bearer '+state.accessToken}});
        if(res.status===429)break;
        if(res.status===401) {
          state.expires=0;
          if(job.unauthorized)state.needsLogin=true;
          job.unauthorized=true;
          state.lastError=state.needsLogin?'Koble til Spotify på nytt':'Fornyer Spotify-tilgang';
          break;
        }
        delete job.unauthorized;
        if(!res.ok)throw Object.assign(Error('Spotify HTTP'),{status:res.status});
        const {items}=await res.json();
        if(!Array.isArray(items))throw Error('Invalid response');
        const rows=items.filter(x=>x?.id && Date.parse(x.release_date)<=Date.now())
          .map(x=>({collectionId:x.id,collectionName:x.name,releaseDate:x.release_date,
            artworkUrl100:x.images?.[0]?.url,spotifyUrl:x.external_urls?.spotify,collectionType:x.album_type}));
        data={day,rows};
        await kv.put(artistKey(id),JSON.stringify(data),{expirationTtl:604800});
      } catch(error) {
        job.attempts=(job.attempts||0)+1;
        if(![400,403,404,410].includes(error.status) && job.attempts<3) {
          state.lastError='Midlertidig Spotify-feil. Prøver igjen.';
          break;
        }
        job.failed++;
        if(!data)data={rows:(state.rows||[]).filter(x=>x.artistName===artist.artistName)};
      }
    }
    if(data.day)stamps[id]=data.day;
    job.rows=top25(job.rows.concat(data.rows.map(row=>({...row,artistName:artist.artistName}))));
    job.attempts=0;
    job.order.shift();
    job.cursor++;
  }
  state.lastBatch=Date.now();
  state.checked=job.cursor;
  state.failed=job.failed||0;
  if(!job.order.length) {
    if(state.failed<state.artists.length) {
      state.rows=job.rows;
      state.updated=new Date().toISOString();
    }
    state.day=day;
    state.lastError=state.failed?state.failed+' artister kunne ikke oppdateres. Nytt forsøk neste natt.':null;
    delete state.job;
  }
}
async function followingTick(kv,now,day,hour) {
  const active=await kv.get('following:queue-active');
  if(active!=='1' && now.getUTCMinutes()!==0 && hour!=='01')return;
  if(Number(await kv.get(pauseKey))>Date.now())return;
  const sweep=await kv.get('spotify:sweep','json')||{};
  const page=await kv.list({prefix:'following:',limit:18,cursor:sweep.cursor});
  const ready=[];
  for(const entry of page.keys) {
    if(entry.name==='following:queue-active')continue;
    const state=await kv.get(entry.name,'json');
    if(!state?.artists?.length || !state.refreshToken || state.needsLogin)continue;
    if(state.retryAt>Date.now()) {
      await kv.put(pauseKey,String(state.retryAt));
      return;
    }
    if(state.job || state.requested || (hour>='01' && state.day!==day))
      ready.push({key:entry.name,state});
  }
  ready.sort((a,b)=>(a.state.lastBatch||0)-(b.state.lastBatch||0));
  if(ready.length) {
    const {key,state}=ready[0];
    const revision=state.revision;
    await processArtists(kv,state,day);
    const latest=await kv.get(key,'json');
    if(latest && latest.revision===revision)await kv.put(key,JSON.stringify(state));
  }
  const pending=!!(sweep.pending || ready.length>1 || (ready[0]?.state.job && !ready[0].state.needsLogin));
  if(!page.list_complete)await kv.put('spotify:sweep',JSON.stringify({cursor:page.cursor,pending}),{expirationTtl:3600});
  else if(sweep.cursor)await kv.delete('spotify:sweep');
  const next=!page.list_complete || pending?'1':'0';
  if(active!==next)await kv.put('following:queue-active',next);
}
async function tick(env){const kv=env.SLIPP_DATA;if(!kv)return;const now=new Date();const local=new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Oslo',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',hourCycle:'h23'}).format(now);const day=local.slice(0,10),hour=local.slice(-2);await followingTick(kv,now,day,hour);
if(now.getUTCMinutes()!==0)return;const catalog=await kv.get('covers','json')||{};try{const base='https://slipp.mathias-bratli.workers.dev';const [e,g]=await Promise.all(['edition.json','genres.json'].map(async p=>(await env.ASSETS.fetch(new Request(base+'/'+p))).json()));const pairs=[...(e.mustListen?.albums||[]),...(e.mustListen?.singles||[]),...(e.sections||[]).flatMap(x=>x.items||[]),...Object.values(g).flatMap(s=>s.flatMap(x=>x.items||[]))];const p=pairs.find(x=>!catalog[x.slice(0,2).join('|')]||Date.now()-catalog[x.slice(0,2).join('|')].time>7*86400000);if(p){const u=new URL(base+'/api/cover');u.search=new URLSearchParams({artist:p[0],title:p[1]});const d=await (await cover(new Request(u))).json();catalog[p.slice(0,2).join('|')]={...d,time:Date.now()};await kv.put('covers',JSON.stringify(catalog))}}catch{}}
async function fridayHealth(env,when) {
  const date=new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Oslo'}).format(when);
  const info={date,checked:new Date().toISOString(),ok:false};
  try {
    const [e,g,a]=await Promise.all(['edition.json','genres.json','singles-audit.json'].map(async path=>{
      const res=await env.ASSETS.fetch(new Request('https://slipp.info/'+path));
      if(!res.ok)throw Error('Missing '+path);
      return res.json();
    }));
    const {albums,singles}=e.mustListen;
    info.edition=e.date;
    info.albums=albums.length;
    info.singles=singles.length;
    const genres=['Indie','R&B','Rock','Country','Pop','Hip-hop','Jazz','Elektronisk','Metal'];
    const start=new Date(Date.parse(date+'T00:00:00Z')-6*86400000).toISOString().slice(0,10);
    const inWindow=r=>r[5].releaseDate>=start && r[5].releaseDate<=date;
    info.ok=e.date===date && a.targetDate===date && singles.length===a.selected &&
      [albums,singles].every(rows=>rows.length>0 && rows.length<=5) && albums.every(inWindow) && singles.every(r=>r[5].releaseDate===date) &&
      Object.keys(g).length===9 && genres.every(k=>g[k]?.[0]?.date===date && g[k][0].items.every(inWindow)) &&
      a.selectedReleases.length===singles.length && singles.every((r,i)=>{
        const x=a.selectedReleases[i];
        return x.artist===r[0] && x.title===r[1] && x.releaseDate===date && x.artwork===r[4];
      });
  } catch {info.ok=false}
  if(!info.ok)console.error('Friday edition missing or inconsistent',date);
  await env.SLIPP_DATA.put('friday:health',JSON.stringify(info),{expirationTtl:86400});
  return info.ok;
}
export default {async scheduled(event,env,ctx){ctx.waitUntil(tick(env));const parts=new Intl.DateTimeFormat('en-GB',{timeZone:'Europe/Oslo',weekday:'short',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(new Date(event.scheduledTime));const local=Object.fromEntries(parts.map(p=>[p.type,p.value]));if(local.weekday==='Fri'&&local.minute==='00'&&local.hour>='06')ctx.waitUntil(fridayHealth(env,new Date(event.scheduledTime)).then(ok=>ok&&['08','12','18'].includes(local.hour)?pushTick(env):undefined).catch(e=>console.error('Friday check',e.name)))},async fetch(request,env){const u=new URL(request.url),kv=env.SLIPP_DATA;if(u.pathname==='/api/friday-status')return reply(await kv.get('friday:health','json')||{ok:false,checked:null});if(u.pathname.startsWith('/api/push/'))return pushApi(request,env);if(u.pathname==='/admin')return env.ASSETS.fetch(new Request(new URL('/admin.html',u),request));if(u.pathname==='/api/admin/status'){if(!env.ADMIN_TOKEN)return reply({error:'Admin not configured'},503);const supplied=request.headers.get('Authorization')||'';const enc=new TextEncoder();const [a,b]=await Promise.all([supplied,'Bearer '+env.ADMIN_TOKEN].map(x=>crypto.subtle.digest('SHA-256',enc.encode(x))));const aa=new Uint8Array(a),bb=new Uint8Array(b);let diff=0;for(let i=0;i<aa.length;i++)diff|=aa[i]^bb[i];if(diff)return reply({error:'Unauthorized'},401);const files={audit:'source-audit.json',collection:'editorial/status.json',verified:'editorial/verified-releases.json',genres:'genres.json',edition:'edition.json',charts:'charts/index.json'};const out={errors:[]};await Promise.all(Object.entries(files).map(async ([k,p])=>{try{const res=await env.ASSETS.fetch(new Request(new URL('/'+p,u)));if(!res.ok)throw Error();out[k]=await res.json()}catch{out.errors.push(p)}}));return reply(out)}if(u.pathname==='/api/cover'||u.pathname==='/.netlify/functions/cover')return cover(request);if(u.pathname==='/api/covers')return reply(kv?await kv.get('covers','json')||{}:{});if(u.pathname==='/api/following'){if(!kv)return reply({error:'Serverlager ikke koblet til'},503);const id=request.headers.get('X-Slipp-Key');if(!id||!/^[a-f0-9-]{36}$/.test(id))return reply({error:'Ugyldig nøkkel'},400);const key='following:'+id;let state=await kv.get(key,'json');if(!state){const legacy=await kv.get('following','json');if(legacy?.id===id){state=legacy;await kv.put(key,JSON.stringify(state),{expirationTtl:2592000})}}if(request.method==='POST'){const d=await request.json();if(!Array.isArray(d.artists)||d.artists.length>1000)return reply({error:'Ugyldig artistliste'},400);const artists=[...new Map(d.artists.filter(a=>a&&typeof a.artistName==='string'&&/^[A-Za-z0-9]{22}$/.test(a.spotifyId)).map(a=>[a.spotifyId,{artistName:a.artistName,spotifyId:a.spotifyId}])).values()];if(!artists.length)return reply({error:'Koble til Spotify på nytt'},400);if(!state||JSON.stringify(state.artists)!==JSON.stringify(artists)){state={id,artists,rows:[],checked:0,requested:true,refreshToken:state?.refreshToken,accessToken:state?.accessToken,expires:state?.expires}}if(typeof d.refreshToken==='string'&&d.refreshToken.length<4096){state.refreshToken=d.refreshToken;state.expires=0;delete state.needsLogin;if(state.job)delete state.job.unauthorized}if(!state.job&&(!state.updated||state.day!==new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Oslo',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date()))){state.requested=true;state.checked=0}state.revision=crypto.randomUUID();await kv.put(key,JSON.stringify(state));if(state.requested||state.job)await kv.put('following:queue-active','1')} if(state?.alias&&!state.job&&!state.requested){const shared=await kv.get(state.alias,'json');if(shared&&shared.artists.map(a=>a.spotifyId).sort().join(',')===state.artists.map(a=>a.spotifyId).sort().join(','))state=shared} return reply({rows:[...new Map([...(state?.rows||[]),...(state?.job?.rows||[])].map(x=>[x.collectionId,x])).values()].sort((a,b)=>b.releaseDate.localeCompare(a.releaseDate)).slice(0,25),checked:state?.job?.cursor??(state?.requested?0:Math.min(state?.checked||0,state?.artists?.length||0)),failed:state?.failed||0,retryAt:state?.retryAt||null,lastError:(state?.lastError==='Spotify rate limit'?'Spotify har satt oppdateringen på pause. Fortsetter tidligst '+new Intl.DateTimeFormat('nb-NO',{timeZone:'Europe/Oslo',dateStyle:'short',timeStyle:'short'}).format(new Date(state.retryAt||Date.now()))+' (norsk tid).':state?.lastError)||(!state?.refreshToken?'Koble til Spotify på nytt':null),pending:!state?.needsLogin&&!!(state?.job||state?.requested),total:state?.artists?.length||0,updated:state?.updated||null})}return env.ASSETS.fetch(request)}};