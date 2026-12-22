"""Fill empty Greek, Esperanto and Albanian translations."""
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

def fields(msg):
    tr=msg.find('translation')
    if tr is None:return ()
    return tuple(n.text or '' for n in tr) if len(tr) else (tr.text or '',)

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
def check(k,vs,lang):
    ph=lambda z:sorted(re.findall('%[n0-9]+',z))
    assert len(vs)==(2 if k[3]=='yes' else 1)
    for v in vs:
        assert v and ph(v)==ph(k[1]) and v.count('\n')==k[1].count('\n'),(k,v)
        assert re.findall(r'</?[a-zA-Z][^>]*>',v)==re.findall(r'</?[a-zA-Z][^>]*>',k[1]),k
        assert v.count(';;')==k[1].count(';;')
        assert v.count('&')==k[1].count('&'),(k,v)
        assert v.startswith(' ')==k[1].startswith(' ') and v.endswith(' ')==k[1].endswith(' '),(k,v)
LANGS=['el','eo','sq']
def planned(lang):
    keys=json.loads(Path('todo.json').read_text())
    sources=list(dict.fromkeys(k[1] for k in keys))
    lines=[]
    for i in [0,61,115,194,233,322,399,502]:
        assert len(lines)==i
        lines.extend(Path('trio'+str(i)).read_text().splitlines())
    assert len(lines)==len(sources)==548 and len(keys)==564
    vals={}
    for s,line in zip(sources,lines):
        row=line.split('~')
        assert len(row)==3
        vals[s]=tuple(row[LANGS.index(lang)].replace('|','\n').split('^'))
    for k in keys:
        check(k,vals[k[1]],lang)
    out={tuple(k):vals[k[1]] for k in keys}
    out.update(extras(lang))
    if lang=='eo':out[('MediaViewer','Save image','','no')]=('Konservi bildon',)
    else:out[('CapabilitiesDialog','Bookmarks','','no')]=('Σελιδοδείκτες' if lang=='el' else 'Faqerojtës',)
    assert len(out)==580
    for k,v in out.items():check(k,v,lang)
    return out
def extras(lang):
    data=json.loads(Path('new15.json').read_text())[lang]
    ks=json.loads(Path('extras15.json').read_text())
    assert len(ks)==len(data)==15
    out={tuple(k):(v,) for k,v in zip(ks,data)}
    for k,vs in out.items():check(k,vs,lang)
    return out
def sync(lang,proposals):
    out=Path('after')
    out.mkdir(exist_ok=True)
    old=fetch(lang)
    (out/(lang+'-before.ts')).write_bytes(old)
    baseline=index(old)
    delta=ET.Element('TS',version='2.1',language=lang)
    groups={}
    pending={}
    assert not (proposals.keys()-baseline.keys())
    for k,vals in proposals.items():
        if any(fields(baseline[k])): continue
        if k[0] not in groups:
            groups[k[0]]=ET.SubElement(delta,'context')
            ET.SubElement(groups[k[0]],'name').text=k[0]
        msg=copy.deepcopy(baseline[k])
        groups[k[0]].append(msg)
        tr=msg.find('translation')
        if tr is None:tr=ET.SubElement(msg,'translation')
        tr.clear()
        if k[3]!='yes':tr.text=vals[0]
        else:
            for v in vals:ET.SubElement(tr,'numerusform').text=v
        pending[k]=vals
    print('AUDIT',lang,'to fill',len(pending))
    if pending:
        live=index(fetch(lang))
        assert live.keys()==baseline.keys() and all(fields(live[k])==fields(m) for k,m in baseline.items())
        raw=b'<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE TS>\n'+ET.tostring(delta,encoding='utf-8')
        (out/(lang+'-delta.ts')).write_bytes(raw)
        try:result=multipart(raw,False,lang)
        except urllib.error.HTTPError as e:
            print('ERROR',lang,e.code)
            raise
        assert not result['translations_updated']
    raw=fetch(lang)
    (out/(lang+'.ts')).write_bytes(raw)
    now=index(raw)
    changed=[k for k,m in baseline.items() if any(fields(m)) and fields(now[k])!=fields(m)]
    failed=[k for k,v in pending.items() if fields(now[k])!=v]
    for k in failed[:3]:print('DIFF',k,fields(now[k]))
    print('PROOF',lang,'previous changed',len(changed),'not verified',len(failed),failed[:3])
    assert not changed and not failed

if __name__=='__main__':
    src=fetch('en')
    assert hashlib.sha256(src).hexdigest()=='814471a61ca2d7a459acb16c91b48af27c6ce713b9f51b4d617850253e0b8920'
    for lang in LANGS:
        sync(lang,planned(lang))
    for lang,s in stat().items():
        if lang in LANGS:print('PROOF',lang,s['translated_strings'],s['total_strings'])
import base64,zlib
out=Path('after')
out.mkdir(exist_ok=True)
stats=stat()
for lang in ['el','eo','sq']:
    raw=fetch(lang)
    server=index(raw)
    base=index(Path('translations/psi_'+lang+'.ts').read_bytes())
    delta=[]
    for k,m in server.items():
        if k in base and fields(base[k])==fields(m) and base[k].find('translation').get('type') is None:continue
        delta.append((k,fields(m),m.find('translation').get('type')))
    print('PROOF',lang,len(server),stats[lang]['translated_strings'],len(delta),Counter(k[2] for k in delta))
    (out/(lang+'.ts')).write_bytes(raw)
    blob=base64.b64encode(zlib.compress(json.dumps(delta,ensure_ascii=False).encode())).decode()
    print('AUDIT',lang,len(blob),hashlib.sha256(blob.encode()).hexdigest())
    for i in range(0,len(blob),3000):
        print('CAT64',lang,blob[i:i+3000])
