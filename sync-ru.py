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

def fields(msg):
    tr=msg.find('translation')
    if tr is None:return ()
    return tuple(n.text or '' for n in tr) if len(tr) else (tr.text or '',)

ks=list(map(tuple,json.loads(Path('extras15.json').read_text())))
def compare(l):
 a=index(fetch(l))
 if l in ('el','eo','sq'):
    print('AUDIT',l,[(k[1],fields(a[k])) for k in ks if any(fields(a[k]))])
    return
 for k,v in zip(ks,translations[l]):
    if fields(a[k])!=(v,):print('DIFF',l,k,fields(a[k]),v)
translations=json.loads(Path('new15.json').read_text())
with ThreadPoolExecutor(4) as pool:list(pool.map(compare,translations))
