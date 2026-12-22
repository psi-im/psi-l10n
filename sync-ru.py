"""Append new avatar and snow messages with full before/after snapshot comparison."""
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
from xml.sax.saxutils import escape
def extend(raw,keys):
    old=index(raw)
    assert set(keys).isdisjoint(old)
    assert {k[:2] for k in old}.isdisjoint(k[:2] for k in keys)
    grouped={}
    for ctx,s,comment,num in keys:
        assert not comment and s and num in ('yes','no')
        msg=ET.Element('message',{'numerus':'yes'} if num=='yes' else {})
        ET.SubElement(msg,'source').text=s
        tr=ET.SubElement(msg,'translation')
        if num=='yes':
            tr.set('type','unfinished')
            for _ in range(2): ET.SubElement(tr,'numerusform')
        else:tr.text=s
        grouped.setdefault(ctx,[]).append(ET.tostring(msg,encoding='unicode',short_empty_elements=False))
    def patch(match):
        c=match.group()
        name=ET.fromstring(c).findtext('name')
        return c[:-10]+''.join(grouped.pop(name,[]))+'</context>'
    xml=re.sub(r'<context>.*?</context>',patch,raw.decode(),flags=re.S)
    extra=''.join('<context><name>'+escape(name)+'</name>'+''.join(messages)+'</context>' for name,messages in grouped.items())
    result=xml.replace('</TS>',extra+'</TS>').encode()
    new=index(result)
    assert new.keys()==old.keys()|set(keys)
    for k,m in old.items():
        assert ET.tostring(m)==ET.tostring(new[k]),k
    return result

def identities(data):
    return {e['id']:(e['attributes']['key'],e['attributes']['context'],e['attributes']['strings']) for e in data}

def main():
    keys=set(map(tuple,json.loads(Path('extras15.json').read_text())))
    assert len(keys)==15
    root=Path('after/before'); root.mkdir(parents=True,exist_ok=True)
    stats=snapshot(root)
    raw=(root/'en.ts').read_bytes()
    assert hashlib.sha256(raw).hexdigest()=='7593e8d7ae3b448cca2be63261a5fb85274e8528548aa8fa478a57fab0723a7a'
    candidate=extend(raw,sorted(keys))
    Path('candidate.ts').write_bytes(candidate)
    oldsrc=list(pages('resource_strings',{'filter[resource]':RESOURCE}))
    (root/'keys.json').write_text(json.dumps(oldsrc))
    old=identities(oldsrc)
    assert len(old)==5314
    assert fetch('en')==raw
    print('PROOF candidate verified existing source',len(index(raw)),'additions',len(keys))
    try:
        result=multipart(candidate,True)
    except urllib.error.HTTPError as exc:
        print('ERROR source upload HTTP',exc.code)
        raise
    newstats=snapshot('after')
    newdata=list(pages('resource_strings',{'filter[resource]':RESOURCE}))
    Path('after/keys.json').write_text(json.dumps(newdata))
    new=identities(newdata)
    missing=[i for i in old if i not in new or new[i]!=old[i]]
    print('PROOF ids',len(old),len(new),'missing or changed',len(missing))
    print('PROOF counts',[(lang,s['translated_strings'],newstats[lang]['translated_strings']) for lang,s in stats.items() if lang!='en' and newstats[lang]['translated_strings']<s['translated_strings']])
    verify(root,'after')
    assert not missing and len(new)==len(old)+len(keys)
    assert not result['strings_deleted']
if __name__=='__main__':main()
