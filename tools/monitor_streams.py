#!/usr/bin/env python3
"""Selah: bounded public-source checks and conservative catalogue repair (stdlib only)."""
import argparse, concurrent.futures as futures, datetime as dt, hashlib, ipaddress
import json, os, pathlib, re, socket, threading, time, unicodedata
import urllib.error, urllib.parse, urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
UA = 'Mozilla/5.0 Selah-LinkMonitor/1.0'
MEDIA = {'hls', 'mp4', 'audio'}
GOOD = {'media_ok', 'hls_ok'}
FAIL = {'not_found', 'invalid_media', 'network_error', 'timeout', 'http_error'}
DNS = {}; LOCKS = {}; CACHE_LOCK = threading.Lock()

def stamp(): return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
def digest(url): return hashlib.sha256(url.encode()).hexdigest()[:24]
def norm(text):
    return re.sub(r'[^a-z0-9]', '', unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode().lower())

def public_url(url):
    p = urllib.parse.urlsplit(url)
    if p.scheme not in {'http', 'https'} or not p.hostname or p.username or p.password:
        raise ValueError('unsupported_url')
    with CACHE_LOCK: cached = DNS.get(p.hostname)
    if cached is None:
        addresses = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == 'https' else 80))
        cached = bool(addresses) and all(ipaddress.ip_address(a[4][0]).is_global for a in addresses)
        with CACHE_LOCK: DNS[p.hostname] = cached
    if not cached: raise ValueError('non_public_address')
    return p

def protected(url, headers=None):
    p = urllib.parse.urlsplit(url)
    return bool(p.username or p.password or
                re.search(r'[?&](token|auth|authorization|password|username|hdnts|expires)=', p.query and '?'+p.query, re.I) or
                re.search(r'/(?:live|movie|series)/[^/]+/[^/]+/\d+', p.path, re.I) or
                any(k.lower() in {'cookie', 'authorization'} for k in (headers or {})))

class Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def fetch(url, limit=131072, headers=None, timeout=6, sample=False):
    p = public_url(url)
    with CACHE_LOCK: semaphore = LOCKS.setdefault(p.hostname, threading.BoundedSemaphore(3))
    safe = {k: v for k, v in (headers or {}).items() if k in {'Referer', 'User-Agent', 'Origin'}}
    h = {'User-Agent': UA, 'Accept-Encoding': 'identity', **safe}
    if sample: h['Range'] = 'bytes=0-4095'
    with semaphore:
        req = urllib.request.Request(url, headers=h)
        with urllib.request.build_opener(Redirects()).open(req, timeout=timeout) as response:
            return response.geturl(), dict(response.headers), response.read(limit)

def signature(body):
    return (len(body)>188 and body[0]==71 and body[188]==71) or body[4:8] in {b'ftyp', b'styp', b'moof'} or body[:4]==b'\x1aE\xdf\xa3' or body[:3] in {b'FLV', b'ID3'}

def probe(source):
    result = {'status': 'unverifiable', 'checkedAt': stamp()}
    url = source.get('url', ''); kind = source.get('type', 'mp4')
    if protected(url, source.get('headers')): return {**result, 'reason': 'protected_source'}
    if kind not in MEDIA: return {**result, 'reason': 'embedded_player_not_tested'}
    try:
        visited = set()
        for _ in range(4):
            if url in visited: return {**result, 'status': 'invalid_media', 'reason': 'playlist_loop'}
            visited.add(url)
            final, headers, body = fetch(url, 131072 if kind == 'hls' else 4096, source.get('headers'), sample=kind!='hls')
            if kind != 'hls':
                return {**result, 'status': 'media_ok' if signature(body) else 'invalid_media'}
            text = body.decode('utf-8-sig', 'replace').strip()
            if not text.startswith('#EXTM3U'): return {**result, 'status': 'invalid_media'}
            lines = [l.strip() for l in text.splitlines() if l.strip()]
            variants = []
            for i, line in enumerate(lines[:-1]):
                if line.startswith('#EXT-X-STREAM-INF:') and not lines[i+1].startswith('#'):
                    h = re.search(r'RESOLUTION=\d+x(\d+)', line)
                    if not re.search('hvc1|hev1|av01', line):
                        variants.append((int(h[1]) if h else 9999, urllib.parse.urljoin(final, lines[i+1])))
            if variants:
                reasonable = [v for v in variants if 0 < v[0] <= 720]
                url = max(reasonable)[1] if reasonable else min(variants)[1]
                continue
            if any(l.startswith('#EXT-X-KEY:') and 'METHOD=NONE' not in l for l in lines):
                return {**result, 'reason': 'encrypted_player_required'}
            segments = [urllib.parse.urljoin(final, l) for l in lines if not l.startswith('#')]
            if not segments: return {**result, 'status': 'invalid_media', 'reason': 'empty_playlist'}
            for segment in segments[-2:]:
                _, _, sample = fetch(segment, 4096, source.get('headers'), sample=True)
                if not signature(sample): return {**result, 'status': 'invalid_media', 'reason': 'invalid_segment'}
            return {**result, 'status': 'hls_ok'}
        return {**result, 'status': 'invalid_media', 'reason': 'too_many_playlists'}
    except urllib.error.HTTPError as e:
        status = 'not_found' if e.code in {404,410} else 'unverifiable' if e.code in {401,403,429,451} else 'http_error'
        return {**result, 'status': status, 'http': e.code}
    except (TimeoutError, socket.timeout): return {**result, 'status': 'timeout'}
    except urllib.error.URLError: return {**result, 'status': 'network_error'}
    except (ValueError, socket.gaierror): return {**result, 'reason': 'invalid_or_unreachable_address'}

def nodes(catalogue):
    for cat in catalogue['categories']:
        for item in cat.get('items', []):
            if item.get('episodes'):
                for ep in item['episodes']: yield ep, 'vod', item
            elif item.get('type') in MEDIA | {'youtube','web'}:
                yield item, 'vod' if cat['id'].startswith('pelis') else 'live', None

def key_for(item, parent=None):
    if item.get('sourceKey'): return item['sourceKey']
    if item.get('tvgId'): return 'tv:'+item['tvgId']
    if parent: return 'episode:'+parent['id']+':'+norm(item.get('name',''))
    return 'item:'+str(item.get('id') or norm(item.get('name','')))

def source_of(item): return {k:item[k] for k in ('url','type') if item.get(k)}
def browser_usable(source): return source.get('type') in MEDIA and not source.get('headers') and not protected(source.get('url',''))

def parse_m3u(text):
    pending = None
    for line in text.splitlines():
        line=line.strip()
        if line.startswith('#EXTINF:'):
            attrs={k.lower():v for k,v in re.findall(r'([\w-]+)="([^"]*)"',line)}
            pending={'id':attrs.get('tvg-id',''), 'name':line.split(',',1)[-1], 'headers':{}}
        elif pending and line.startswith('#EXTVLCOPT:'):
            k,_,v=line[11:].partition('=')
            if k in {'http-referrer','http-user-agent','http-origin'}:
                pending['headers'][{'http-referrer':'Referer','http-user-agent':'User-Agent','http-origin':'Origin'}[k]]=v
        elif pending and line.startswith(('https://','http://')):
            yield {**pending,'url':line,'type':'hls' if '.m3u8' in line.lower() else 'mp4'}
            pending=None

def trusted_match(candidate, record):
    """Exact reviewed identity AND approved endpoint pattern. Never loose title matching."""
    if candidate.get('type') not in MEDIA or protected(candidate.get('url',''), candidate.get('headers')): return False
    identity=record.get('identity',{})
    if identity.get('kind')=='channel':
        allowed_ids=identity.get('feedIds',[])
        if candidate.get('id') not in allowed_ids and candidate.get('id','').split('@')[0] not in allowed_ids: return False
    else:
        if norm(candidate.get('name','')) not in {norm(x) for x in identity.get('reviewedNames',[])}: return False
        year=str(identity.get('year') or '')
        if not year or year not in candidate.get('name','')+' '+urllib.parse.unquote(candidate['url']): return False
    p=urllib.parse.urlsplit(candidate['url'])
    return any((p.hostname==rule['host'] or (rule.get('subdomains') and p.hostname.endswith('.'+rule['host']))) and
               re.fullmatch(rule['pathPattern'],p.path) for rule in record.get('approvedEndpoints',[]))

def archive_repair(url):
    p=urllib.parse.urlsplit(url);parts=p.path.split('/')
    if not p.hostname or not (p.hostname=='archive.org' or p.hostname.endswith('.archive.org')): return []
    marker='download' if 'download' in parts else 'items' if 'items' in parts else None
    if not marker: return []
    pos=parts.index(marker)
    if len(parts)<pos+3:return []
    ident=parts[pos+1];filename=urllib.parse.unquote('/'.join(parts[pos+2:]))
    try:
        _,_,body=fetch('https://archive.org/metadata/'+urllib.parse.quote(ident),5000000)
        meta=json.loads(body)
        if meta.get('is_dark') or not any(f.get('name')==filename and not f.get('private') for f in meta.get('files',[])):return []
        canonical='https://archive.org/download/'+urllib.parse.quote(ident)+'/'+urllib.parse.quote(filename,safe='/')
        result=[{'url':canonical,'type':'mp4'}]
        # Archive's own metadata supplies mirrors for this exact item/file.
        for field in ('d1','d2'):
            host=meta.get(field,'');directory=meta.get('dir','')
            if host.endswith('.archive.org') and directory.startswith('/'):
                result.append({'url':'https://'+host+directory+'/'+urllib.parse.quote(filename,safe='/'),'type':'mp4'})
        return result
    except (OSError,ValueError): return []

def live_youtube(channel_id):
    if not re.fullmatch(r'UC[\w-]{22}',channel_id):return None
    try:
        _,_,body=fetch('https://www.youtube.com/channel/'+channel_id+'/live',2200000)
        match=re.search(r'ytInitialPlayerResponse\s*=\s*',body.decode('utf8','replace'))
        if not match:return None
        obj,_=json.JSONDecoder().raw_decode(body.decode('utf8','replace')[match.end():])
        v=obj.get('videoDetails',{});live=obj.get('microformat',{}).get('playerMicroformatRenderer',{}).get('liveBroadcastDetails',{})
        if obj.get('playabilityStatus',{}).get('status')=='OK' and v.get('channelId')==channel_id and (v.get('isLive') or live.get('isLiveNow')):
            return {'url':'https://www.youtube.com/watch?v='+v['videoId'],'type':'youtube','verifiedAt':stamp()}
    except (OSError,ValueError,KeyError):pass
    return None

def atomic(path, obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.tmp')
    with tmp.open('w',encoding='utf8',newline='\n') as stream:
        json.dump(obj,stream,ensure_ascii=False,indent=2);stream.write('\n');stream.flush();os.fsync(stream.fileno())
    os.replace(tmp,path)

def run(catalogue, registry, state, scope='live', limit=1000, budget=720, checker=probe, discover=True):
    started=time.monotonic();groups={};changes=[];quarantine=[];results={}
    for item,kind,parent in nodes(catalogue):
        if scope!='all' and kind!='live':continue
        k=key_for(item,parent);groups.setdefault(k,[]).append((item,kind,parent))
    # Rotate checks so a partial run cannot starve entries at the end of the catalogue.
    keys=list(groups);cursor=state.get('cursor',{}).get(scope,0)%max(1,len(keys));keys=(keys[cursor:]+keys[:cursor])[:limit]
    feeds=None
    def get_feeds():
        nonlocal feeds
        if feeds is None:
            feeds=[]
            for url in registry.get('discoveryFeeds',[]):
                try:
                    _,_,body=fetch(url,2000000);feeds.extend(parse_m3u(body.decode('utf8-sig','replace')))
                except (OSError,ValueError):pass
        return feeds
    def cached_check(source):
        h=digest(source.get('url','')+json.dumps(source.get('headers',{}),sort_keys=True))
        if h not in results:results[h]=checker(source)
        return results[h]
    # Parallelise independent primaries; fallback discovery remains bounded and sequential.
    primaries={k:source_of(groups[k][0][0]) for k in keys}
    primary_results={}
    with futures.ThreadPoolExecutor(max_workers=8) as pool:
        for offset in range(0,len(keys),16):
            if time.monotonic()-started>budget*.7:break
            future_map={pool.submit(checker,primaries[k]):k for k in keys[offset:offset+16]}
            for f in futures.as_completed(future_map):
                k=future_map[f]
                try:primary_results[k]=f.result()
                except Exception:primary_results[k]={'status':'unverifiable','checkedAt':stamp()}
    keys=[k for k in keys if k in primary_results]
    for k in keys:
        item,kind,parent=groups[k][0];primary=primaries[k];result=primary_results[k];record=registry.get('entries',{}).get(k,{})
        old=state.setdefault('entries',{}).get(k,{})
        failures=(old.get('failures',0)+1) if old.get('urlHash')==digest(primary.get('url','')) else 1
        if result['status'] not in FAIL:failures=0
        current={'urlHash':digest(primary.get('url','')),'status':result['status'],'checkedAt':result.get('checkedAt',stamp()),'failures':failures}
        state['entries'][k]=current
        alternatives=[]
        for s in item.get('fallbacks',[])+record.get('sources',[]):
            if s.get('url')!=primary.get('url') and browser_usable(s) and s.get('url') not in {a['url'] for a in alternatives}:alternatives.append(s)
        replacement=None
        time_left=time.monotonic()-started<budget
        if time_left and primary.get('type')=='youtube' and discover and record.get('identity',{}).get('youtubeChannel'):
            replacement=live_youtube(record['identity']['youtubeChannel'])
        elif time_left and result['status'] in FAIL and failures>=2:
            candidates=alternatives[:5]
            if discover:
                candidates+=archive_repair(primary.get('url',''))
                if record.get('approvedEndpoints'):
                    candidates += [s for s in get_feeds() if trusted_match(s,record)][:8]
            for s in candidates:
                if s.get('url')==primary.get('url') or not browser_usable(s):continue
                check=cached_check(s)
                if check['status'] in GOOD:
                    replacement={**{a:s[a] for a in ('url','type')},'verifiedAt':check.get('checkedAt',stamp())};break
        elif time_left and result['status'] in GOOD:
            # Keep at most two recently tested backups warm, without replacing a healthy primary.
            for s in alternatives[:2]:
                if time.monotonic()-started>budget:break
                check=cached_check(s)
                if check['status'] in GOOD:s['verifiedAt']=check.get('checkedAt',stamp())
        if replacement and replacement['url']!=primary.get('url'):
            for target,_,_ in groups[k]:target.update(url=replacement['url'],type=replacement['type'])
            changes.append({'key':k,'fromHash':digest(primary.get('url','')),'toHash':digest(replacement['url']),'at':stamp()})
            current.update(urlHash=digest(replacement['url']),status='repaired',failures=0)
            alternatives=[s for s in alternatives if s['url']!=replacement['url']]
        # Only publish backups checked during this run or the preceding seven days.
        fresh=[]
        for s in alternatives:
            try:recent=dt.datetime.fromisoformat(s.get('verifiedAt','')).timestamp()>time.time()-7*86400
            except ValueError:recent=False
            if recent and (not replacement or s.get('url')!=replacement['url']):fresh.append(s)
        for target,_,_ in groups[k]:
            target['fallbacks']=[{a:s[a] for a in ('url','type','verifiedAt') if a in s} for s in fresh[:4]]
    state.setdefault('cursor',{})[scope]=(cursor+len(keys))%max(1,len(groups))
    state['lastRunAt']=stamp()
    unresolved=[{'key':k,'status':state['entries'][k]['status'],'failures':state['entries'][k]['failures']} for k in keys if state['entries'][k]['status'] in FAIL]
    return {'checked':len(primary_results),'changes':changes,'unresolved':unresolved,'statusCounts':dict(__import__('collections').Counter(r['status'] for r in primary_results.values()))}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=pathlib.Path,default=ROOT);p.add_argument('--scope',choices=['live','all'],default='live');p.add_argument('--apply',action='store_true');p.add_argument('--limit',type=int,default=1000);p.add_argument('--budget',type=int,default=720);p.add_argument('--no-discovery',action='store_true');a=p.parse_args()
    cfg=a.root/'config/channels.json';registry=a.root/'config/source-registry.json';health=a.root/'config/stream-health.json'
    original=json.loads(cfg.read_text(encoding='utf8'));catalogue=json.loads(json.dumps(original));reg=json.loads(registry.read_text(encoding='utf8'));state=json.loads(health.read_text(encoding='utf8')) if health.exists() else {'entries':{}}
    if not isinstance(catalogue.get('categories'),list) or len(catalogue['categories'])<1:raise ValueError('Invalid catalogue')
    report=run(catalogue,reg,state,a.scope,a.limit,a.budget,discover=not a.no_discovery)
    if a.apply:
        # Keep every title, series, episode and category; only source fields/fallbacks can change.
        if len(list(nodes(catalogue)))!=len(list(nodes(original))):raise ValueError('Catalogue preservation check failed')
        if catalogue!=original:atomic(cfg,catalogue)
        atomic(health,state)
        atomic(a.root/'config/stream-report.json',{'generatedAt':stamp(),**report})
    print(json.dumps({'apply':a.apply,**report},ensure_ascii=True))

if __name__=='__main__':main()
