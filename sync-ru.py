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
def fields(msg):
    tr=msg.find('translation')
    if tr is None:return ()
    return tuple(n.text or '' for n in tr) if len(tr) else (tr.text or '',)

def planned():
    keys=list(map(tuple,json.loads(Path('active.json').read_text())))
    assert len(keys)==205
    ru=index(Path('translations/psi_ru.ts').read_bytes())
    uk=Path('uk.txt').read_text().splitlines()
    assert len(uk)==len(keys)
    result={'ru':{},'uk':{}}
    for k,line in zip(keys,uk):
        rus=fields(ru[k])
        result['ru'][k]=rus+(rus[-1],) if len(rus)==3 else rus
        result['uk'][k]=tuple(line.replace('|','\n').split('~'))
        for lng,translations in result.items():
            assert len(translations[k])==(4 if k[3]=='yes' else 1)
            for s in translations[k]:
                ph=lambda z:sorted(re.findall('%[n0-9]+',z))
                assert s and ph(s)==ph(k[1]) and s.count('\n')==k[1].count('\n'),(lng,k)
    for ctx,source,ukrainian in [('ImageViewer','All files (*)','Усі файли (*)'),('ImageViewer','Error','Помилка'),('OptionsTabSecurity','Ready','Готово')]:
        k=(ctx,source,'','no')
        result['ru'][k]=({'Error':'Ошибка','All files (*)':'Все файлы (*)','Ready':'Готов'}[source],)
        result['uk'][k]=(ukrainian,)
    return result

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
        if len(vals)==1:tr.text=vals[0]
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
    print('PROOF',lang,'previous changed',len(changed),'not verified',len(failed),failed[:3])
    assert not changed and not failed

if __name__=='__main__':
    todo=planned()
    src=fetch('en')
    assert hashlib.sha256(src).hexdigest()=='7593e8d7ae3b448cca2be63261a5fb85274e8528548aa8fa478a57fab0723a7a'
    assert len(index(src))==5314
    assert set(todo['ru'])<=index(src).keys()
    for lang,proposals in todo.items():
        sync(lang,proposals)
    for lang,s in stat().items():
        if lang in todo:print('PROOF',lang,s['translated_strings'],s['total_strings'])
