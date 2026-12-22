"""Fill missing Russian Qt translations for Psi+ and verify the round trip."""
import argparse
import copy
import getpass
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote

API = 'https://rest.api.transifex.com/'
RESOURCE = 'o:tehnick:p:psi-plus:r:full'
LANGUAGE = 'l:ru'
MIME = 'application/vnd.api+json'


def request(path, body=None, mime=MIME):
    req = urllib.request.Request(API + path, data=body, headers={'Accept': MIME, 'Content-Type': mime})
    req.add_unredirected_header('Authorization', 'Bearer ' + token)
    with urllib.request.urlopen(req, timeout=60) as response:
        return response.read()


def job(kind, body, mime=MIME, source=False):
    path = ('resource_strings_async_' if source else 'resource_translations_async_') + kind
    job_id = json.loads(request(path, body, mime))['data']['id']
    for _ in range(60):
        time.sleep(3)
        raw = request(path + '/' + quote(job_id, safe=':'))
        if kind == 'downloads' and raw.removeprefix(b'\xef\xbb\xbf').lstrip().startswith(b'<'):
            return raw
        attrs = json.loads(raw)['data']['attributes']
        if attrs['status'] == 'failed' or attrs.get('errors'):
            raise RuntimeError('ERROR job '+str(attrs.get('errors'))[:380])
        if kind == 'uploads' and attrs['status'] == 'succeeded':
            print('Upload completed', attrs.get('details'))
            return attrs.get('details')
    raise SystemExit('Polling timed out. Pull again before retrying.')


from urllib.parse import urlencode
from concurrent.futures import ThreadPoolExecutor
import hashlib
from collections import Counter
token=os.environ['TX_TOKEN']

def fetch(lang):
    src=lang=='en'
    attr={'file_type':'default','pseudo':False}
    rel={'resource':{'data':{'type':'resources','id':RESOURCE}}}
    if not src:
        attr['mode']='default'
        rel['language']={'data':{'type':'languages','id':'l:'+lang}}
    data={'type':'resource_strings_async_downloads' if src else 'resource_translations_async_downloads','attributes':attr,'relationships':rel}
    return job('downloads',json.dumps({'data':data}).encode(),source=src)

def pages(path,params):
    url=path+'?'+urlencode(params)
    while url:
        data=json.loads(request(url))
        yield from data['data']
        url=data['links'].get('next')
        if url:
            assert url.startswith(API)
            url=url[len(API):]

def key(c,m):
    return (c.findtext('name'),m.findtext('source'),m.findtext('comment',''),m.get('numerus','no'))

def index(raw):
    root=ET.fromstring(raw)
    assert root.tag=='TS'
    result={}
    for c in root.findall('context'):
        for m in c.findall('message'):
            k=key(c,m)
            assert k not in result,k
            result[k]=m
    return result

def stat():
    return {e['id'].split(':')[-1]:e['attributes'] for e in pages('resource_language_stats',{'filter[project]':'o:tehnick:p:psi-plus','filter[resource]':RESOURCE}) if e['id'].startswith(RESOURCE+':l:')}

def snapshot(folder):
    out=Path(folder)
    out.mkdir(exist_ok=True)
    stats=stat()
    print('AUDIT langs',len(stats),sorted(stats),flush=True)
    assert len(stats)>=30
    (out/'stats.json').write_text(json.dumps(stats))
    def save(lang):
        assert re.fullmatch('[a-zA-Z0-9_@-]+',lang)
        for i in range(3):
            try:
                raw=fetch(lang)
                ET.fromstring(raw)
                (out/(lang+'.ts')).write_bytes(raw)
                return
            except Exception as exc:
                if i==2:raise
                time.sleep(6)
    save('en')
    source=(out/'en.ts').read_bytes()
    src=index(source)
    print('PROOF en',hashlib.sha256(source).hexdigest(),len(src),Counter(m.find('translation').get('type') if m.find('translation') is not None else '-' for m in src.values()),flush=True)
    print('AUDIT sample',repr(source[:180]),flush=True)
    with ThreadPoolExecutor(5) as workers:
        list(workers.map(save,sorted(set(stats)-{'en'})))
    print('AUDIT saved',folder,len(list(out.glob('*.ts'))),flush=True)
    return stats

def audit():
    stats=snapshot('before')
    source=Path('before/en.ts').read_bytes()
    src=index(source)
    local=index(Path('translations/psi_ru.ts').read_bytes())
    wanted={k:m for k,m in local.items() if m.find('translation').get('type') not in ('vanished','obsolete') and k not in src}
    print('AUDIT new',len(wanted),Counter(k[3] for k in wanted))
    print('AUDIT diff contexts',Counter(k[0] for k in wanted).most_common(12))
    print('AUDIT unique',len(set(k[:2] for k in src)),len(set(k[:2] for k in wanted)),len(set(k[:2] for k in src)&set(k[:2] for k in wanted)))
    print('AUDIT stats',stats['ru']['total_strings'],stats['ru']['translated_strings'])
    import base64
    for k in wanted: print('KEY64',base64.b64encode(json.dumps(k).encode()).decode())
    strings=list(pages('resource_strings',{'filter[resource]':RESOURCE}))
    Path('before/keys.json').write_text(json.dumps(strings))
    print('AUDIT keys',len(strings))
    flat=set((e['attributes']['context'] or '',e['attributes']['key']) for e in strings)
    rawkeys=set(k[:2] for k in src)
    print('AUDIT key differences',len(flat-rawkeys),len(rawkeys-flat),list(flat-rawkeys)[:2],list(rawkeys-flat)[:2])
audit()
