"""Operator workflow for the approved private rtellus-maint.com lab.

No GoDaddy API credentials, public service records, paid inference, or new cluster.
The certificate step prompts for public DNS-01 TXT records. Private endpoint setup,
synthetic users and cutover are separate explicitly authorized phases.
"""
import argparse
import base64
import hashlib
import http.cookiejar
import json
import os
import re
import secrets
import ssl
import subprocess
import sys
import shutil
import tempfile
import time
from uuid import uuid4
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import build_opener, HTTPCookieProcessor, HTTPSHandler, ProxyHandler, Request

from scripts.activate_gcp_features import command
from scripts.complete_gcp_release import state, context_check, module, stream
from scripts.enterprise_lab_acceptance import PRIVATE, private_path, save
from scripts.finish_enterprise_project import private_forward
from scripts.prepare_gcp_features import ROOT, DEPARTMENTS, tenants
from scripts.prepare_private_endpoints import cert_pair, validate_config
from scripts.deploy_private_keycloak import profile
from scripts.enable_enterprise_access import discovery_preflight
from scripts.run_private_identity_lab import LoginForm, NoRedirect, call, expect
from scripts.verify_live_sso import validate_accounts, ROLES
from scripts.onboard_departments import api

SETTINGS=json.loads((ROOT/'config/identity/rtellus-lab.json').read_text())
PROJECT=SETTINGS['project']; DOMAIN=SETTINGS['domain']
ID='id.'+DOMAIN; STUDIO='agents.'+DOMAIN
IDP='https://'+ID; CALLBACK='https://'+STUDIO+'/'
REALM='lsk-enterprise'; ISSUER=IDP+'/realms/'+REALM
CFG=PRIVATE/'private-endpoints-config.json'
OIDC=PRIVATE/'private-oidc.json'
ACCOUNTS=PRIVATE/'approved-lab-sso.json'
MAPPING=PRIVATE/'rtellus-oidc-subjects.json'
BINDINGS=PRIVATE/'rtellus-oidc-bindings.json'
TLS=PRIVATE/'tls'/'rtellus'
VOL='lsk-rtellus-acme'


def pinned_image(tag):
    if re.fullmatch(r'[^\s@]+@sha256:[0-9a-f]{64}',tag): return tag
    if not re.fullmatch(r'[^\s@]+:[A-Za-z0-9_.-]+',tag): raise ValueError('Explicit image tag or digest required')
    output=command('docker','buildx','imagetools','inspect',tag)
    match=re.findall(r'^Digest:\s+(sha256:[0-9a-f]{64})\s*$',output,re.M)
    if len(match)!=1: raise ValueError('Cannot resolve an unambiguous registry manifest digest')
    return tag.rsplit(':',1)[0]+'@'+match[0]


def cert_paths():
    return {label:{'certificate':str(TLS/(label+'-fullchain.pem')),'key':str(TLS/(label+'-key.pem'))} for label in ('identity','studio')}


def config(keycloak,proxy,connection):
    return {'domain':DOMAIN,'zone':SETTINGS['zone'],'identity':{'id_host':ID,'studio_host':STUDIO,
            'ingress_class':'lsk-private','ingress_namespace':'lsk-ingress','tls_secret':'keycloak-tls',
            'database_secret':'keycloak-db','bootstrap_secret':'keycloak-bootstrap','image':keycloak,
            'cloud_sql_connection':connection,'proxy_image':proxy,'service_account':'lsk-keycloak'},'tls':cert_paths()}


def existing_certificates():
    missing=[label+'/'+kind for label,paths in cert_paths().items()
             for kind,path in paths.items() if not Path(path).is_file()]
    if missing:
        raise SystemExit('Certificate export incomplete: '+', '.join(missing)+
                         '. Run cert-status, then resume certificates. No deployment performed.')
    for label,host in (('identity',ID),('studio',STUDIO)):
        cert_pair(cert_paths()[label],host)


DNS_RESOLVERS=('https://dns.google/resolve','https://cloudflare-dns.com/dns-query')


def txt_matches(payload,name,value):
    return payload.get('Status')==0 and any(
        r.get('type')==16 and str(r.get('name','')).rstrip('.').lower()==name.lower()
        and r.get('data') in (value,json.dumps(value))
        for r in payload.get('Answer',[]) or [])


def public_dns_ready(name,value,report=True):
    results=[]
    for resolver in DNS_RESOLVERS:
        label=urlsplit(resolver).hostname
        try:
            url=resolver+'?'+urlencode({'name':name,'type':'TXT'})
            with build_opener(ProxyHandler({}),HTTPSHandler(context=ssl.create_default_context())).open(
                Request(url,headers={'Accept':'application/dns-json'}),timeout=10
            ) as response:
                data=json.loads(response.read(65536))
            matched=txt_matches(data,name,value)
            status='exact match' if matched else 'DNS status '+str(data.get('Status'))+'; matching TXT absent'
        except (OSError,ValueError,TypeError,AttributeError) as exc:
            matched=False
            status='HTTPS DNS query failed: '+type(exc).__name__
        if report:print(label+': '+status,flush=True)
        results.append(matched)
    return all(results)


def certificate_status(tool):
    for label,paths in cert_paths().items():
        print(label+': '+', '.join(k+'='+('present' if Path(v).is_file() else 'missing') for k,v in paths.items()))
    active=command('docker','ps','--filter','name=lsk-acme-','--format','{{.Names}}').strip()
    print('Active ACME gate:',active or 'none')
    result=subprocess.run([shutil.which('docker') or 'docker','volume','inspect',VOL],
                          stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    if result.returncode:
        print('ACME volume unavailable; cannot check cached certificates.')
        return
    image=pinned_image(tool)
    if not image.startswith('certbot/certbot@sha256:'):raise ValueError('Use official Certbot image')
    for host in (ID,STUDIO):
        # Check existence only; never print the certificate/key data.
        root='/etc/letsencrypt/live/'+host
        status=command('docker','run','--rm','--mount','type=volume,source='+VOL+',target=/etc/letsencrypt,readonly',
                       '--entrypoint','sh',image,'-c',
                       'if test -s "$1/fullchain.pem" && test -s "$1/privkey.pem"; then echo present; else echo missing; fi',
                       'lsk-cert-status',root).strip()
        print(host+' ACME volume pair: '+status)
    print('If an ACME gate is active, do not start another certificate request.')


def acquire_certificate(image,email,host):
    """Wait for two public DNS resolvers; never send a premature Enter."""
    docker=shutil.which('docker')
    if not docker:raise ValueError('Docker is required')
    name='lsk-acme-'+uuid4().hex[:12]
    with tempfile.TemporaryDirectory(prefix='lsk-dns-gate-') as tmp:
        path=Path(tmp)
        shutil.copyfile(ROOT/'scripts/acme_dns_gate.py',path/'hook.py')
        cmd=[docker,'run','--rm','--name',name,'--mount','type=volume,source='+VOL+',target=/etc/letsencrypt',
             '--mount','type=bind,source='+str(path)+',target=/lsk-dns-gate',image,
             'certonly','--manual','--preferred-challenges','dns','--non-interactive','--agree-tos','--no-eff-email',
             '--email',email,'--cert-name',host,'-d',host,'--keep-until-expiring',
             '--manual-auth-hook','python /lsk-dns-gate/hook.py']
        proc=subprocess.Popen(cmd,cwd=ROOT)
        try:
            deadline=time.monotonic()+120
            challenge=path/'challenge.json'
            while not challenge.exists():
                if proc.poll() is not None:
                    if proc.returncode:raise SystemExit('Certbot exited before DNS verification; inspect the displayed error.')
                    return  # Existing valid certificate required no new challenge.
                if time.monotonic()>=deadline:raise SystemExit('Timed out waiting for Certbot challenge; stopped before validation.')
                time.sleep(1)
            row=json.loads(challenge.read_text(encoding='utf-8'))
            if row.get('host')!=host or not re.fullmatch('[A-Za-z0-9_-]{43}',row.get('value','')):
                raise ValueError('Invalid ACME challenge file')
            value=row['value'];fqdn='_acme-challenge.'+host
            print('\nADD OR UPDATE THIS TXT RECORD IN GODADDY:',flush=True)
            print('Name:',fqdn.removesuffix('.rtellus-maint.com'),'\nValue:',value,flush=True)
            print('Waiting automatically for Google and Cloudflare public DNS. Do not press Enter.',flush=True)
            deadline=time.monotonic()+1200
            while True:
                if proc.poll() is not None:raise SystemExit('Certbot exited unexpectedly before verification.')
                if public_dns_ready(fqdn,value):
                    print('Exact TXT visible in both public resolvers; submitting ACME validation.',flush=True)
                    (path/'verified.tmp').write_text(json.dumps(row),encoding='utf-8')
                    (path/'verified.tmp').replace(path/'verified.json')
                    break
                if time.monotonic()>=deadline:raise SystemExit('TXT not visible after 20 minutes. Check authoritative DNS; no validation submitted.')
                print('TXT not yet visible; checking again in 20 seconds.',flush=True)
                time.sleep(20)
            try:rc=proc.wait(timeout=300)
            except subprocess.TimeoutExpired:raise SystemExit('Certbot timed out after DNS verification.') from None
            if rc:raise SystemExit('Certificate authority did not issue the certificate; inspect the displayed error.')
        finally:
            if proc.poll() is None:
                subprocess.run([docker,'rm','-f',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False)
                # If daemon cleanup is unsuccessful the hook has no acknowledgement
                # on a pre-validation timeout and remains blocked, not submitted.
                if proc.poll() is None:proc.terminate()
                try:proc.wait(timeout=10)
                except subprocess.TimeoutExpired:proc.kill();proc.wait()


def certificates(email,tool):
    if not email or '@' not in email or any(c.isspace() for c in email): raise ValueError('Provide ACME contact email')
    # Never overwrite a deployed certificate using this initial-issue workflow.
    if CFG.exists() or OIDC.exists(): raise ValueError('Existing endpoint configuration: use a reviewed certificate rotation, not initial issuance')
    if command('docker','ps','--filter','name=lsk-acme-','--format','{{.Names}}').strip():
        raise SystemExit('An ACME gate is already active. Complete or cancel that terminal before retrying.')
    image=pinned_image(tool)
    if not image.startswith('certbot/certbot@sha256:'): raise ValueError('Use official Certbot image')
    print('Certificate tool:',image,flush=True)
    if input('Review the image above. Enter ISSUE to continue: ').strip()!='ISSUE': raise SystemExit('Cancelled')
    TLS.mkdir(parents=True,exist_ok=True)
    stream('docker','volume','create',VOL)
    for label,host in (('identity',ID),('studio',STUDIO)):
        paths=cert_paths()[label]
        if all(Path(p).exists() for p in paths.values()):
            cert_pair(paths,host);print('Existing valid certificate:',host);continue
        if any(Path(p).exists() for p in paths.values()): raise ValueError('Partial export: inspect private TLS directory before retry')
        print('GoDaddy TXT name: _acme-challenge.'+host.removesuffix('.rtellus-maint.com'),flush=True)
        acquire_certificate(image,email,host)
        for k,filename in (('certificate','fullchain.pem'),('key','privkey.pem')):
            # Capture the PEM privately; never echo it to the terminal.
            data=command('docker','run','--rm','--mount','type=volume,source='+VOL+',target=/etc/letsencrypt,readonly',
                         '--entrypoint','cat',image,'/etc/letsencrypt/live/'+host+'/'+filename)
            with private_path(Path(paths[k])).open('x',encoding='ascii',newline='\n') as out:out.write(data)
        cert_pair(paths,host)
        print('Certificate/key match and SAN verified:',host)
    print('Certificate export complete. Keep the ACME volume and private keys protected; renewal requires separate reviewed rotation.')


def kub(ctx,*args):return command('kubectl','--context',ctx,*args)


def prepare(s,ctx):
    existing_certificates()
    connection=command('terraform','-chdir=infra/gcp','output','-raw','sql_connection_name').strip()
    if OIDC.exists() and (not CFG.exists() or json.loads(private_path(OIDC).read_text())!=profile(json.loads(private_path(CFG).read_text())['identity'])):
        raise ValueError('Existing OIDC profile differs; review before preparing')
    if CFG.exists():
        c=json.loads(private_path(CFG).read_text())
        if c.get('domain')!=DOMAIN or c.get('identity',{}).get('id_host')!=ID or c.get('identity',{}).get('studio_host')!=STUDIO:
            raise ValueError('Existing private config belongs to a different domain; do not overwrite')
        validate_config(c)
        if c['tls']!=cert_paths() or c['identity'].get('cloud_sql_connection')!=connection:raise ValueError('Unexpected certificate paths or SQL connection')
    else:
        platform=json.loads(kub(ctx,'-n',s['namespace'],'get','deployment','lsk-platform','-o','json'))
        proxy=next(x['image'] for x in platform['spec']['template']['spec']['initContainers'] if x['name']=='cloud-sql-proxy')
        c=config(pinned_image(SETTINGS['keycloak_tag']),pinned_image(proxy),connection)
        validate_config(c)
        print('Keycloak:',c['identity']['image'],'\nCloud SQL proxy:',c['identity']['proxy_image'])
        if input('Review image digests. Enter PREPARE to continue: ').strip()!='PREPARE':raise SystemExit('Cancelled')
        save(CFG,c)
    args=['--project',PROJECT,'--config',str(CFG)]
    module('scripts.prepare_private_endpoints','plan',*args)
    module('scripts.prepare_private_endpoints','apply',*args,'--confirm-domain-and-tls')
    existing=kub(ctx,'-n','lsk-identity','get','deployment','lsk-keycloak','--ignore-not-found','-o','json').strip()
    if existing:
        pod=json.loads(existing)['spec']['template']['spec']
        actual={x['name']:x['image'] for x in pod['containers']+pod.get('initContainers',[])}
        if actual.get('keycloak')!=c['identity']['image'] or actual.get('cloud-sql-proxy')!=c['identity']['proxy_image']:
            raise ValueError('Existing Keycloak image differs; review manually')
        ingress=json.loads(kub(ctx,'-n','lsk-identity','get','ingress','lsk-keycloak','-o','json'))
        if ingress['spec'].get('ingressClassName')!='lsk-private' or [x['host'] for x in ingress['spec']['rules']]!=[ID]:
            raise ValueError('Existing Keycloak ingress differs; review manually')
        kub(ctx,'-n','lsk-identity','rollout','status','deployment/lsk-keycloak','--timeout=8m')
    else:
        module('scripts.deploy_private_keycloak','deploy','--project',PROJECT,'--config',str(PRIVATE/'keycloak-private.json'),
               '--apply','--confirm-private-prerequisites')
    print('Private IdP ready; verify client connectivity before staging.')


def https_session():
    return build_opener(ProxyHandler({}),NoRedirect(),HTTPCookieProcessor(http.cookiejar.CookieJar()), HTTPSHandler(context=ssl.create_default_context()))


def admin_token(ctx):
    raw=json.loads(kub(ctx,'-n','lsk-identity','get','secret','keycloak-bootstrap','-o','json'))['data']
    creds={k:base64.b64decode(raw[k]).decode() for k in ('username','password')}
    result=call(https_session(),IDP+'/realms/master/protocol/openid-connect/token','POST',
                {'grant_type':'password','client_id':'admin-cli',**creds},form=True)
    return expect(result,200)['access_token']


def new_accounts(ctx):
    discovery_preflight(json.loads(private_path(OIDC).read_text()))
    if ACCOUNTS.exists() or MAPPING.exists() or BINDINGS.exists():
        if ACCOUNTS.exists() and MAPPING.exists():
            validate_accounts(json.loads(private_path(ACCOUNTS).read_text()))
            print('Existing account/mapping files retained. Verification must establish their current access.')
            return
        raise ValueError('Partial provisioning: review account file and actual Keycloak users before retry')
    token=admin_token(ctx)
    session=https_session()
    root=IDP+'/admin/realms/'+REALM+'/users'
    prefix='lsk-lab-'+secrets.token_hex(5)
    rows=[{'department':d,'role':r,'username':prefix+'-'+d+'-'+r,'password':secrets.token_urlsafe(32)}
          for d in DEPARTMENTS for r in ROLES]
    validate_accounts(rows)
    save(ACCOUNTS,rows)
    mappings=[]
    for row in rows:
        username=row['username']
        payload={'username':username,'enabled':True,'emailVerified':True,'firstName':'Synthetic','lastName':'Lab',
                 'email':username+'@example.invalid','requiredActions':[],
                 'credentials':[{'type':'password','value':row['password'],'temporary':False}]}
        result=call(session,root,'POST',payload,token=token)
        if result[0]!=201:raise ValueError('Keycloak account creation failed: HTTP '+str(result[0]))
        users=expect(call(session,root+'?'+urlencode({'username':username,'exact':'true'}),token=token),200)
        if len(users)!=1 or users[0].get('username')!=username or not users[0].get('id'):
            raise ValueError('Cannot resolve immutable subject for new account')
        mappings.append({'department':row['department'],'role':row['role'],'subject':users[0]['id']})
    save(MAPPING,mappings)
    print('24 disposable lab accounts created. Their passwords remain in the private local account file.')


def authorize(row,wrong=False):
    session=https_session()
    verifier=secrets.token_urlsafe(48); nonce=secrets.token_urlsafe(24)
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    url=ISSUER+'/protocol/openid-connect/auth?'+urlencode({'client_id':'lsk-studio','redirect_uri':CALLBACK,
          'response_type':'code','scope':'openid profile','state':nonce,'code_challenge':challenge,'code_challenge_method':'S256'})
    status,_,html=call(session,url)
    if status!=200:raise ValueError('Cannot retrieve login form')
    parser=LoginForm();parser.feed(html.decode())
    action=urljoin(url,parser.action or '')
    parsed=urlsplit(action)
    if not parser.action or parsed.scheme!='https' or parsed.netloc!=ID or not parsed.path.startswith('/realms/'+REALM+'/login-actions/'):
        raise ValueError('Unexpected login form origin')
    status,headers,_=call(session,action,'POST',{'username':row['username'],'password':row['password'],'credentialId':''},form=True)
    target=urlsplit(headers.get('Location',''));callback=urlsplit(CALLBACK)
    if status not in (302,303) or (target.scheme,target.netloc,target.path)!=(callback.scheme,callback.netloc,callback.path):
        raise ValueError('Unexpected authorization callback; inspect account requirements')
    q=parse_qs(target.query)
    if q.get('state')!=[nonce] or len(q.get('code',[]))!=1:raise ValueError('Invalid callback state or code')
    result=call(session,ISSUER+'/protocol/openid-connect/token','POST',{'grant_type':'authorization_code','client_id':'lsk-studio',
                'redirect_uri':CALLBACK,'code':q['code'][0],'code_verifier':secrets.token_urlsafe(48) if wrong else verifier},
                form=True,origin=CALLBACK.rstrip('/'))
    if wrong:
        if result[0] not in (400,401):raise ValueError('Wrong PKCE verifier accepted')
        return None
    data=expect(result,200)
    if result[1].get('Access-Control-Allow-Origin')!=CALLBACK.rstrip('/'):raise ValueError('Token response lacks exact Studio CORS origin')
    return data['access_token']


def require_release(s,ctx,sha):
    from scripts.operations_acceptance import provenance
    if not provenance(s,ctx,sha).get('registry_tag_and_spec_match'):raise ValueError('Running image differs from requested release')


def pre_cutover(s,ctx,sha):
    require_release(s,ctx,sha)
    rows=validate_accounts(json.loads(private_path(ACCOUNTS).read_text()))
    directory=PRIVATE/'department_credentials'
    tenant_ids=tenants(directory,DEPARTMENTS)
    apps={d:json.loads((directory/(d+'.json')).read_text())['app_id'] for d in DEPARTMENTS}
    count=denied=0
    authorize(rows[0],wrong=True)
    with private_forward(ctx,s['namespace']) as base:
        for row in rows:
            d,r=row['department'],row['role']; token=authorize(row)
            result=api(base,'GET','/v1/me',token)
            if result.get('tenant')!=tenant_ids[d] or result.get('role')!=r:raise ValueError('Unexpected department or role')
            api(base,'GET','/v1/apps/'+apps[d]+'/documents',token)
            count+=1
            if r=='viewer':
                for target in DEPARTMENTS:
                    if target==d:continue
                    try:api(base,'GET','/v1/apps/'+apps[target]+'/documents',token)
                    except RuntimeError as exc:
                        if 'HTTP 403' not in str(exc) and 'HTTP 404' not in str(exc):raise
                        denied+=1
                    else:raise ValueError('Cross-tenant document disclosure')
    if (count,denied)!=(24,56):raise ValueError('Incomplete pre-cutover matrix')
    save(PRIVATE/'rtellus-sso-precutover.json',{'project':PROJECT,'release_sha':sha,'tenant_role_matches':count,
         'cross_tenant_denials':denied,'wrong_pkce_rejected':True,'scope':'Live HTTPS IdP code flow with private platform API; not Studio browser acceptance'})
    print('Pre-cutover verified: 24 role mappings, 56 cross-tenant denials, wrong PKCE rejected.')


def helm_values(ctx,s):
    return json.loads(command('helm','--kube-context',ctx,'-n',s['namespace'],'get','values','lsk-platform','-o','json'))


def staged(s,ctx):
    access=json.loads(private_path(OIDC).read_text())
    discovery_preflight(access)
    if access!=profile(json.loads(private_path(CFG).read_text())['identity']):raise ValueError('OIDC config is not the approved profile')
    live=helm_values(ctx,s).get('enterpriseAccess',{})
    if live.get('enabled'):raise ValueError('Enterprise ingress already enabled; do not stage over it')
    want={**access,'enabled':False,'verifierOnly':True}
    if live.get('verifierOnly'):
        if live!=want:raise ValueError('Existing staged OIDC profile differs')
        print('Exact OIDC verifier already staged')
    else:
        module('scripts.enable_enterprise_access','--project',PROJECT,'--config',str(OIDC),'--stage','--apply')


def bind(s,ctx):
    mapping=json.loads(private_path(MAPPING).read_text())
    if BINDINGS.exists():
        receipt=json.loads(private_path(BINDINGS).read_text())['bindings']
        if len(receipt)!=24 or [{k:r[k] for k in ('department','role','subject')} for r in receipt]!=mapping or not all(r.get('application_granted') is True for r in receipt):
            raise ValueError('Partial or different binding receipt; review before retry')
        print('Existing complete binding receipt retained')
        return
    token=command('gcloud','secrets','versions','access','latest','--project',PROJECT,'--secret','lsk-ai-bootstrap').strip()
    if not token:raise ValueError('Empty bootstrap token')
    with private_forward(ctx,s['namespace']) as base:
        stream(sys.executable,'-m','scripts.bind_enterprise_subjects','--mapping',str(MAPPING),'--receipt',str(BINDINGS),
               '--url',base,'--apply',env={**os.environ,'BOOTSTRAP_TOKEN':token})


def revision(s,ctx):
    rows=json.loads(command('helm','--kube-context',ctx,'-n',s['namespace'],'history','lsk-platform','-o','json'))
    latest=rows[-1]
    if latest.get('status')!='deployed':raise ValueError('Expected deployed Helm revision')
    return int(latest['revision'])


def cutover(s,ctx,sha):
    from playwright.sync_api import sync_playwright
    # Fail before changing access if Chromium is unavailable.
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True);browser.close()
    old=helm_values(ctx,s)
    if not old.get('enterpriseAccess',{}).get('verifierOnly') or old.get('enterpriseAccess',{}).get('enabled'):
        raise ValueError('Expected the separately staged verifier')
    pre_cutover(s,ctx,sha)
    previous=revision(s,ctx)
    print('Emergency rollback revision:',previous,flush=True)
    module('scripts.enable_enterprise_access','--project',PROJECT,'--config',str(OIDC),'--confirm-private-sso','--apply')
    upgraded=revision(s,ctx)
    try:
        module('scripts.verify_live_sso','--project',PROJECT,'--release-sha',sha,'--accounts',str(ACCOUNTS),'--confirm-approved-lab-identities')
    except Exception:
        # No database changes are made by the identity Helm upgrade. Roll back
        # only our own immediately succeeding revision, never an unrelated release.
        if upgraded==previous+1 and revision(s,ctx)==upgraded:
            stream('helm','--kube-context',ctx,'-n',s['namespace'],'rollback','lsk-platform',str(previous),'--wait','--timeout','10m')
            print('Browser validation failed; previous staged release restored.')
        else:print('Concurrent Helm change: do not roll back automatically; review revision',previous)
        raise
    print('Live SSO technical observation complete. Independent account-disablement and security approval still required.')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('phase',choices=('plan','cert-status','certificates','prepare','stage','cutover','verify'))
    p.add_argument('--project',required=True);p.add_argument('--release-sha')
    p.add_argument('--email');p.add_argument('--certbot-image',default=SETTINGS['certificate_tool'])
    p.add_argument('--confirm-public-certificates',action='store_true')
    p.add_argument('--confirm-private-deployment',action='store_true')
    p.add_argument('--confirm-synthetic-admins',action='store_true')
    p.add_argument('--confirm-cutover',action='store_true')
    a=p.parse_args()
    if a.project!=PROJECT:p.error('This workflow is restricted to the approved lab project')
    os.umask(0o077)
    if a.phase=='plan':
        print('Private IdP:',IDP,'\nPrivate Studio:',CALLBACK,'\nPublic certificate TXT names:')
        for host in (ID,STUDIO):print('_acme-challenge.'+host)
        print('No public A records. Separate TLS keys. No cloud or DNS changes in plan.');return
    if a.phase=='cert-status':
        certificate_status(a.certbot_image);return
    if a.phase=='certificates':
        if not a.confirm_public_certificates:p.error('Confirm public certificate issuance (hostnames appear in CT logs)')
        certificates(a.email,a.certbot_image);return
    if a.phase=='prepare' and not a.confirm_private_deployment:p.error('Confirm private endpoint resources and Keycloak replica costs')
    if a.phase in ('stage','cutover','verify') and not re.fullmatch('[a-f0-9]{40}',a.release_sha or ''):p.error('Exact deployed release SHA required')
    if a.phase=='stage' and not a.confirm_synthetic_admins:p.error('Confirm creation of 24 synthetic accounts including eight tenant admins')
    if a.phase=='cutover' and not a.confirm_cutover:p.error('Confirm password-login disablement, private connectivity and recovery access')
    s=state(PROJECT);ctx=context_check(s)
    if a.phase=='prepare':prepare(s,ctx)
    elif a.phase=='stage':
        require_release(s,ctx,a.release_sha);staged(s,ctx);new_accounts(ctx);bind(s,ctx);pre_cutover(s,ctx,a.release_sha)
    elif a.phase=='cutover':cutover(s,ctx,a.release_sha)
    else:module('scripts.verify_live_sso','--project',PROJECT,'--release-sha',a.release_sha,'--accounts',str(ACCOUNTS),'--confirm-approved-lab-identities')


if __name__=='__main__':main()
