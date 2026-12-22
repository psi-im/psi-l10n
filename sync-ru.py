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


def job(kind, body, mime=MIME):
    path = 'resource_translations_async_' + kind
    job_id = json.loads(request(path, body, mime))['data']['id']
    for _ in range(60):
        time.sleep(3)
        raw = request(path + '/' + quote(job_id, safe=':'))
        if kind == 'downloads' and raw.removeprefix(b'\xef\xbb\xbf').lstrip().startswith(b'<'):
            return raw
        attrs = json.loads(raw)['data']['attributes']
        if attrs['status'] == 'failed' or attrs.get('errors'):
            print('ERROR job', kind, attrs['status'], [(str(e.get('code'))[:70],str(e.get('detail'))[:280]) for e in (attrs.get('errors') or [])[:5]])
            raise SystemExit('Transifex rejected the job. Check the resource and language permissions.')
        if kind == 'uploads' and attrs['status'] == 'succeeded':
            print('Upload completed', attrs.get('details'))
            return
    raise SystemExit('Polling timed out. Pull again before retrying.')


def pull():
    data = {'type': 'resource_translations_async_downloads',
            'attributes': {'file_type': 'default', 'mode': 'default', 'pseudo': False},
            'relationships': {'resource': {'data': {'type': 'resources', 'id': RESOURCE}},
                              'language': {'data': {'type': 'languages', 'id': LANGUAGE}}}}
    return ET.fromstring(job('downloads', json.dumps({'data': data}).encode()))


def upload(content):
    boundary = secrets.token_hex(24)
    parts = []
    for name, value in [('resource', RESOURCE.encode()), ('language', LANGUAGE.encode()),
                        ('file_type', b'default'), ('content', content)]:
        head = f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'
        if name == 'content':
            head += '; filename="psi_ru.ts"\r\nContent-Type: application/octet-stream'
        parts.append((head + '\r\n\r\n').encode() + value + b'\r\n')
    parts.append(f'--{boundary}--\r\n'.encode())
    job('uploads', b''.join(parts), 'multipart/form-data; boundary=' + boundary)


def entries(root):
    if root.tag != 'TS' or root.get('language', '').split('_')[0] != 'ru':
        raise SystemExit('Expected a Russian Qt TS catalog.')
    result = {}
    for ctx in root.findall('context'):
        for msg in ctx.findall('message'):
            tr = msg.find('translation')
            if tr is not None and tr.get('type') in ('obsolete', 'vanished'):
                continue
            key = (ctx.findtext('name'), msg.findtext('source'), msg.findtext('comment', ''), msg.get('numerus', 'no'))
            if key in result:
                raise SystemExit('Duplicate catalog entry')
            result[key] = msg
    return result


def forms(msg):
    tr = msg.find('translation')
    if tr is None:
        return ()
    if len(tr):
        return tuple(n.text or '' for n in tr)
    return (tr.text or '',)


def prepare(server, local):
    delta = ET.Element('TS', version='2.1', language='ru')
    groups = {}
    for key, msg in server.items():
        if key not in local or any(forms(msg)):
            continue
        candidate = local[key]
        fields = forms(candidate)
        if not fields or candidate.find('translation').get('type') or not all(fields):
            continue
        if len(fields) != (3 if key[3] == 'yes' else 1):
            raise SystemExit('Unexpected plural count')
        def placeholders(s):
            return sorted(re.findall(r'%L?(?:n|[0-9]+)', s))
        if any(placeholders(f) != placeholders(key[1]) for f in fields):
            raise SystemExit('Placeholder mismatch')
        if key[0] not in groups:
            groups[key[0]] = ET.SubElement(delta, 'context')
            ET.SubElement(groups[key[0]], 'name').text = key[0]
        groups[key[0]].append(copy.deepcopy(candidate))
    return delta


def run(args):
    local_root = ET.parse(args.catalog).getroot()
    local = entries(local_root)
    # The server still has two strings from the original viewer.
    viewer = ET.SubElement(local_root, 'context')
    ET.SubElement(viewer, 'name').text = 'ImageViewer'
    for source, translation in [('All files (*)', 'Все файлы (*)'), ('Error', 'Ошибка')]:
        key = ('ImageViewer', source, '', 'no')
        if key not in local:
            msg = ET.SubElement(viewer, 'message')
            ET.SubElement(msg, 'source').text = source
            ET.SubElement(msg, 'translation').text = translation
            local[key] = msg
    snapshot = pull()
    ET.ElementTree(snapshot).write('before_ru.ts', encoding='utf-8', xml_declaration=True)
    remote = entries(snapshot)
    import base64
    def report(kind, key, msg):
        row = json.dumps([kind, key, forms(msg), msg.find('translation').get('type') if msg.find('translation') is not None else None], ensure_ascii=False)
        print('ROW64 ' + base64.b64encode(row.encode()).decode())
    print('AUDIT existing', sum(any(forms(m)) for m in remote.values()))
    for k,m in remote.items():
        if k not in local:
            report('missing', k, m)
        elif any(forms(m)) and forms(m) != forms(local[k]):
            report('different', k, m)
        elif not any(forms(m)) and m.get('numerus') == 'yes':
            report('plural', k, m)
    import hashlib
    def digest(items):
        return hashlib.sha256(json.dumps(sorted((k, forms(m)) for k,m in items.items())).encode()).hexdigest()
    print('PROOF snapshot', digest(remote))
    if not remote or not remote.keys() & local.keys():
        raise SystemExit('No matching Transifex keys')
    delta = prepare(remote, local)
    updates = entries(delta)
    if len(updates) < 10:
        for k,m in updates.items(): report('pending',k,m)
    print('Server entries:', len(remote), 'empty matches to fill:', len(updates))
    print('Local keys missing on server:', len(local.keys() - remote.keys()))
    print('PROOF updates', digest(updates))
    from urllib.parse import urlencode
    path = 'resource_translations?' + urlencode({'filter[resource]': RESOURCE,'filter[language]': LANGUAGE,'filter[translated]':'false','include':'resource_string'})
    data = json.loads(request(path))
    print('AUDIT API pending',len(data['data']),bool(data.get('links',{}).get('next')))
    for entry in data.get('included',[])[:10]:
        attrs = entry['attributes']
        print('AUDIT source',entry['id'][-32:],str({k:attrs.get(k) for k in ['key','context','strings']})[:146])
    for entry in data['data'][:10]:
        print('AUDIT target',entry['id'][-42:], entry['attributes'].get('strings'))
    stats = json.loads(request('resource_language_stats?' + urlencode({'filter[project]':'o:tehnick:p:psi-plus','filter[language]':LANGUAGE})))
    for row in stats['data']:
        print('AUDIT stats',row['id'],{k:v for k,v in row['attributes'].items() if k in ('total_strings','translated_strings','untranslated_strings')})
    for key in ('Ready','Error','All files (*)'):
        res = json.loads(request('resource_translations?' + urlencode({'filter[resource]':RESOURCE, 'filter[language]':LANGUAGE,'include':'resource_string','filter[resource_string][key]':key})))
        print('AUDIT key', key, len(res['data']))
        for row in res.get('included',[])[:2]:
            print('AUDIT string sample',str({k:row['attributes'].get(k) for k in ['key','context','strings']})[:140])
        for row in res.get('included',[]):
            if any(t in str(row['attributes']) for t in ('ImageViewer','OptionsTabSecurity')):
                tr = next(a for a in res['data'] if a['relationships']['resource_string']['data']['id']==row['id'])
                print('AUDIT found',key,row['attributes'].get('context'),tr['attributes']['strings'])
    for k,m in remote.items():
        if not any(forms(m)):
            print('AUDIT xml', ET.tostring(m, encoding='unicode').strip().replace('\\n',' ')[:130])
    if args.publish and updates:
        if digest(updates) != 'e270cbb47cbf9d4a54481a38dd45bb61fd02c7835f0211be03e40073e1047944':
            raise SystemExit('Candidates changed since review')
        if digest(remote) != '0254b6e977fb2dcb716c41a3fd12bc65434e36e1ac7d7d73bcd4ba91c02be19c' or len(updates) != 359:
            raise SystemExit("Server state differs from the reviewed snapshot")
        if any(any(forms(remote[k])) for k in updates):
            raise SystemExit("Refusing to replace a non-empty translation")
        fresh = entries(pull())
        if remote.keys() != fresh.keys() or any(forms(m) != forms(fresh[k]) for k,m in remote.items()):
            raise SystemExit('Translations changed during preparation. Run again.')
        upload(b'<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE TS>\n' +
               ET.tostring(delta, encoding='utf-8', short_empty_elements=False))
        after = entries(pull())
        print('AUDIT remaining empty', sum(not any(forms(m)) for m in after.values()))
        print('AUDIT prior changes', sum(any(forms(m)) and (k not in after or forms(m)!=forms(after[k])) for k,m in remote.items()))
        print('AUDIT unconfirmed', sum(k not in after or forms(m)!=forms(after[k]) for k,m in updates.items()))
        expected = {k:forms(m) for k,m in remote.items() if any(forms(m))}
        expected.update({k:forms(m) for k,m in updates.items()})
        if any(k not in after or forms(after[k]) != values for k,values in expected.items()):
            raise SystemExit('Round-trip mismatch. Review before retrying.')
        print('Verified previous and uploaded translations:', len(expected))
        remote = after
    imported = 0
    for key in remote.keys() & local.keys():
        msg = remote[key]
        tr = msg.find('translation')
        if not forms(msg) or not all(forms(msg)) or tr.get('type') or forms(msg) == forms(local[key]):
            continue
        if key[3] == 'yes' and len(forms(msg)) == 4 and forms(msg)[:3] == forms(local[key]):
            continue
        target = local[key]
        target.remove(target.find('translation'))
        target.append(copy.deepcopy(tr))
        imported += 1
    print('Server translations imported into output:', imported)
    ET.ElementTree(local_root).write('merged_ru.ts', encoding='utf-8', xml_declaration=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('catalog', type=Path, nargs='?', default=Path('psi_ru.ts'))
    parser.add_argument('--publish', action='store_true')
    args = parser.parse_args()
    token = os.environ.get('TX_TOKEN') or (getpass.getpass('Transifex API token: ') if os.isatty(0) else '')
    if not token:
        raise SystemExit('Missing TX_TOKEN in the transifex environment')
    try:
        run(args)
    except urllib.error.HTTPError as exc:
        raise SystemExit(f'Transifex HTTP {exc.code}') from None
