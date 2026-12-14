#!/usr/bin/env python3
"""Mail the result of one deploy (called by nexora-deploy). Standard library only.

Settings come from /etc/nexora-deploy/mail.env (KEY=value lines):
    SMTP_HOST=smtp.gmail.com   SMTP_PORT=587
    SMTP_USER=<gmail address>  SMTP_PASSWORD=<16-character app password>
    MAIL_TO=<comma-separated addresses that always get the mail>
The commit's author and the pusher are added, unless they are GitHub noreply addresses.
"""
import argparse
import gzip
import os
import smtplib
import socket
import subprocess
from email.message import EmailMessage

CONFIG = '/etc/nexora-deploy/mail.env'
NAMES = {'hrm': 'HRM API', 'erp': 'ERP API', 'ai': 'Agentic AI', 'web': 'Web'}
REPOS = {'hrm': 'TCL-HRM-API', 'erp': 'TCL-NEXORA-ERP-API', 'ai': 'TCL-AGENTIC-AI', 'web': 'TCL-HRM-SITE'}
TAIL = 200


def settings():
    conf = {}
    with open(CONFIG) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, value = line.split('=', 1)
                conf[key.strip()] = value.strip().strip('"').strip("'")
    return conf


def git(repo_dir, *args):
    try:
        return subprocess.run(['git', '-C', repo_dir, *args], capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception:  # the mail matters more than the details
        return ''


def usable(address):
    address = (address or '').strip()
    return '@' in address and 'noreply' not in address.lower()


def main():
    p = argparse.ArgumentParser()
    for name in ('app', 'env', 'status', 'requested', 'deployed', 'repo-dir', 'log', 'seconds', 'run-url', 'pusher'):
        p.add_argument('--' + name, default='')
    a = p.parse_args()

    conf = settings()
    ok = a.status == '0'
    name = NAMES.get(a.app, a.app)
    short = (a.deployed if ok and a.deployed != 'unknown' else a.requested)[:7]
    rev = a.deployed if a.deployed and a.deployed != 'unknown' else (a.requested or 'HEAD')
    commit = git(a.repo_dir, 'log', '-1', '--format=%s%n%an <%ae>', rev)
    subject_line, _, author = commit.partition('\n')
    author_email = git(a.repo_dir, 'log', '-1', '--format=%ae', rev)

    with open(a.log, errors='replace') as f:
        lines = f.read().splitlines()
    minutes, seconds = divmod(int(a.seconds or 0), 60)

    if ok:
        subject = f'✅ {name} deployed to {a.env} ({short})'
    else:
        reason = {'124': 'timed out after 45 minutes', '75': 'waited an hour for another deploy'}.get(a.status, f'failed, exit {a.status}')
        subject = f'❌ {name} {a.env} deploy {reason} ({short})'

    body = [
        subject, '',
        f'Repository:   tclinformatix/{REPOS.get(a.app, a.app)}',
        f'Environment:  {a.env} on {socket.gethostname()}',
        f'Commit:       {a.deployed}' + (f' (requested {a.requested})' if a.requested and not a.deployed.startswith(a.requested) else ''),
        f'Message:      {subject_line}',
        f'Author:       {author}',
        f'Pushed by:    {a.pusher or "-"}',
        f'Took:         {minutes} min {seconds} s',
        f'GitHub run:   {a.run_url or "-"}',
        f'Server log:   {a.log}',
        '',
    ]
    if ok:
        body.append('The new version is running. The full log is attached.')
    else:
        body += ['The services were not restarted if the failure came before that step, so the previous',
                 f'version is still serving. Last {TAIL} lines of the log:', '', '-' * 72]
        body += lines[-TAIL:]
        body += ['-' * 72, '', 'The full log is attached.']

    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = f'Nexora deploys <{conf["SMTP_USER"]}>'
    to = [x.strip() for x in conf.get('MAIL_TO', conf['SMTP_USER']).split(',') if x.strip()]
    for extra in (author_email, a.pusher):
        if usable(extra) and extra.lower() not in [t.lower() for t in to]:
            to.append(extra.strip())
    msg['To'] = ', '.join(to)
    msg.set_content('\n'.join(body))
    with open(a.log, 'rb') as f:
        msg.add_attachment(gzip.compress(f.read()), maintype='application', subtype='gzip',
                           filename=os.path.basename(a.log) + '.gz')

    with smtplib.SMTP(conf.get('SMTP_HOST', 'smtp.gmail.com'), int(conf.get('SMTP_PORT', '587')), timeout=30) as s:
        s.starttls()
        s.login(conf['SMTP_USER'], conf['SMTP_PASSWORD'])
        s.send_message(msg)
    print(f'== mailed {", ".join(to)}')


if __name__ == '__main__':
    main()
