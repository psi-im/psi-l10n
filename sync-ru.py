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

def values(path):
    out={}
    for k,m in index(path.read_bytes()).items():
        tr=m.find('translation')
        if tr is None: continue
        fields=tuple(n.text or '' for n in tr) if len(tr) else (tr.text or '',)
        if any(fields): out[k]=fields
    return out

def verify(before,after):
    saved=lost=changed=0
    for path in sorted(Path(before).glob('*.ts')):
        if path.name=='en.ts': continue
        old=values(path)
        now=values(Path(after)/path.name)
        missing=[k for k in old if k not in now]
        modified=[k for k,v in old.items() if k in now and now[k]!=v]
        saved+=len(old)
        lost+=len(missing)
        changed+=len(modified)
        print('LANG',path.name,len(old),len(now),len(missing),len(modified))
        if missing or modified:print('DIFF',path.name,(missing+modified)[:3])
    print('PROOF translations',saved,'lost',lost,'changed',changed)
    assert not lost and not changed

def multipart(raw,source,lang='ru'):
    bound=secrets.token_hex(24)
    fields={'resource':RESOURCE}
    if source:fields.update(keep_translations='true',replace_edited_strings='false')
    else:fields.update(language='l:'+lang,file_type='default')
    payload=b''
    for n,v in fields.items():
        payload+=(f'--{bound}\r\nContent-Disposition: form-data; name="{n}"\r\n\r\n{v}\r\n').encode()
    payload+=(f'--{bound}\r\nContent-Disposition: form-data; name="content"; filename="psi.ts"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
    payload+=raw+f'\r\n--{bound}--\r\n'.encode()
    return job('uploads',payload,'multipart/form-data; boundary='+bound,source=source)
def identities(data):
    return {e['id']:(e['attributes']['key'],e['attributes']['context'],e['attributes']['strings']) for e in data}

def final():
    root=Path('archive')
    old=identities(json.loads((root/'before/keys.json').read_text()))
    new=identities(json.loads((root/'after/keys.json').read_text()))
    assert len(old)==5106 and len(new)==5314
    assert all(new.get(i)==v for i,v in old.items())
    keys={tuple(k) for k in json.loads(Path('active.json').read_text())}
    extra={('ImageViewer','All files (*)','','no'),('ImageViewer','Error','','no'),('OptionsTabSecurity','Ready','','no')}
    def tx(k):
        return (k[0].replace(':',r'\:'), k[1])
    created={(new[i][1],new[i][0]) for i in new.keys()-old.keys()}
    expected={tx(k) for k in keys|extra}
    print('PROOF preserved',len(old),'new',len(created),'unexpected',len(created-expected),list(created-expected)[:3])
    assert created==expected
    verify(root/'before',root/'after')
    stats=stat()
    assert all(x['total_strings']==5314 for x in stats.values())
    for lang in ['ru','uk']:
        raw=fetch(lang)
        path=Path('final')/(lang+'.ts')
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(raw)
        current=values(path)
        previous=values(root/'before'/(lang+'.ts'))
        assert all(current.get(k)==v for k,v in previous.items())
        print('PROOF final',lang,stats[lang]['translated_strings'],len(current),'added keys present',len((keys|extra)&current.keys()))
        assert (keys|extra)<=current.keys()
    print('PROOF language count',len(stats)-1)
final()
