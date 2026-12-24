"""Container-side Certbot hook: wait for the operator's public DNS verification.

This file is mounted with a one-use shared directory. It never changes DNS.
The host kills the whole Certbot container if verification fails or times out.
"""
import json
import os
from pathlib import Path
import re
import time


def challenge(environ):
    host=environ.get('CERTBOT_IDENTIFIER') or environ.get('CERTBOT_DOMAIN','')
    token=environ.get('CERTBOT_VALIDATION','')
    if host not in ('id.lab.rtellus-maint.com','agents.lab.rtellus-maint.com') or not re.fullmatch(r'[A-Za-z0-9_-]{43}',token):
        raise ValueError('Unexpected ACME challenge')
    return {'host':host,'value':token}


def main():
    directory=Path('/lsk-dns-gate')
    # The Certbot hook runner may continue after a failed hook. Only return
    # successfully after host approval; on invalid input or I/O failure wait
    # without acknowledging, so the host can remove the container safely.
    try:
        row=challenge(os.environ)
        tmp=directory/'challenge.tmp'
        tmp.write_text(json.dumps(row),encoding='utf-8')
        tmp.replace(directory/'challenge.json')
        while True:
            ack=directory/'verified.json'
            if ack.exists() and json.loads(ack.read_text(encoding='utf-8'))==row:
                return
            time.sleep(1)
    except Exception:
        while True:time.sleep(5)


if __name__=='__main__':main()
