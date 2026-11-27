#!/usr/bin/env python3
"""Read-only PDF parse plus disposable existing Catalog projection. Never opens apps.

原始附件、解析文字和派生索引只写私有隔离；不执行PDF动作。
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys

REPO=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(REPO/'src'),str(REPO/'tools')]
import c1_preflight as g
from local_files import anchored_stream,version,Catalog
from private_audit_redaction import redact


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser();p.add_argument('--source',required=True);p.add_argument('--private-parent',required=True);p.add_argument('--attempt',required=True);p.add_argument('--root',required=True);a=p.parse_args()
    source=Path(a.source);parent=Path(a.private_parent)
    g.directory(source,private=True);g.directory(parent,private=True)
    receipt=json.loads(g.regular_bytes(parent/('pdf-receipt-'+a.attempt+'.json')))
    g.require(receipt['status']=='ONE_PDF_DOWNLOADED' and len(receipt['files'])==1
              and receipt['previous_get_count']==3 and 0<receipt['new_get_count']<=7
              and receipt['total_get_count']==3+receipt['new_get_count'],'one_pdf_receipt_required')
    entry=receipt['files'][0];meta=json.loads(g.regular_bytes(source/'response-06.json'))
    assignments=json.loads(g.regular_bytes(source/'response-03.json'));assignment=assignments[2]
    g.require(entry['file_id']==str(meta['id']) and entry['mime']=='application/pdf'
              and entry['response']=='file-'+str(meta['id'])+'.pdf','one_pdf_identity_required')
    body=parent/('c1-private-'+a.attempt)/entry['response']
    with anchored_stream(body) as f:
        before=os.fstat(f.fileno());raw=f.read(10_000_001);after=os.fstat(f.fileno())
    g.require(before.st_nlink==1 and before.st_size==len(raw)==entry['bytes']==meta['size']
              and len(raw)<=10_000_000 and hashlib.sha256(raw).hexdigest()==entry['sha256']
              and (before.st_dev,before.st_ino,before.st_mtime_ns,before.st_ctime_ns)==(after.st_dev,after.st_ino,after.st_mtime_ns,after.st_ctime_ns),'pdf_integrity_failed')
    from run_real_data_replay import prepare
    # Existing prepare installs no-network/no-subprocess/private-write audit guards.
    wb=prepare(source,a.root);root=Path(a.root);data=root/'data'
    scope='course_'+str(assignment['course_id']);fid=str(meta['id']);revision=version(meta)
    target=data/'courses'/scope/'files'/fid/revision/meta['filename'];target.parent.mkdir(parents=True,mode=0o700)
    with target.open('xb') as f:f.write(raw)
    with sqlite3.connect(data/'history.sqlite3') as db:
        db.execute('INSERT INTO downloads VALUES(?,?,?,?,?)',(scope,fid,revision,str(target),entry['sha256']))
    from pypdf import PdfReader
    reader=PdfReader(io.BytesIO(raw),strict=True)
    g.require(not reader.is_encrypted and 0<len(reader.pages)<=100,'pdf_structure_unsupported')
    pages=[];danger=[]
    def check_action(value,location):
        if value is None:return
        value=value.get_object() if hasattr(value,'get_object') else value
        if isinstance(value,dict):
            if str(value.get('/S'))!='/GoTo':danger.append(location+' '+str(value.get('/S')))
            if value.get('/Next') is not None:danger.append(location+' chained_action')
    catalog=reader.trailer['/Root'];check_action(catalog.get('/OpenAction'),'OpenAction')
    if catalog.get('/AA'):danger.append('catalog additional_actions')
    names=catalog.get('/Names');names=names.get_object() if hasattr(names,'get_object') else names
    if names and any(names.get(k) for k in ('/JavaScript','/EmbeddedFiles')):danger.append('embedded content')
    form=catalog.get('/AcroForm');form=form.get_object() if hasattr(form,'get_object') else form
    if form and (form.get('/XFA') or form.get('/Fields')):danger.append('interactive form')
    if catalog.get('/AF') or catalog.get('/Collection'):danger.append('attached content')
    for i,page in enumerate(reader.pages):
        if page.get('/AA'):danger.append('page additional_actions')
        for annotation in page.get('/Annots',[]):
            annotation=annotation.get_object();check_action(annotation.get('/A'),'annotation')
            if str(annotation.get('/Subtype')) in ('/RichMedia','/Screen','/Movie','/Sound','/FileAttachment') or annotation.get('/EF'):danger.append('active annotation')
            if annotation.get('/AA'):danger.append('annotation additional_actions')
        text=page.extract_text() or ''
        g.require(len(text)<=1_000_000,'page_text_limit')
        pages.append({'page':i+1,'text':text})
    g.require(sum(len(p['text']) for p in pages)<=5_000_000,'pdf_text_limit')
    c=Catalog(data,__import__('settings').canvas_url());e=next(x for x in c.entries if x['file_id']==fid)
    with c.open_verified(e['key']) as verified:
        g.require(verified.path==target and verified.unchanged(),'catalog_pdf_binding_failed')
    result={'pdf_sha256':entry['sha256'],'pdf_file':str(target),'catalog_key':e['key'],'source_metadata_sha256':g.digest(g.regular_bytes(source/'response-06.json')),'assignment':{'alias':'A3','id':assignment['id'],'description':assignment.get('description'),'submission_types':assignment.get('submission_types'),'html_url':assignment.get('html_url')},'pages':pages,'active_features':danger,'safe_for_local_preview':not danger,'integrity':'HASH_SIZE_PDF_STRUCTURE_AND_EXISTING_CATALOG_VERIFIED'}
    (root/'pdf-inspection.json').write_text(json.dumps(redact(result),ensure_ascii=False,indent=2))
    print(json.dumps({'integrity':'PASS','pages':len(pages),'text_characters':sum(len(p['text']) for p in pages),'active_features':len(danger),'catalog_verified':True,'native_open_performed':False}))

if __name__=='__main__':main()
