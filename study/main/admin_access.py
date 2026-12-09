"""Researcher links are signed separately from participant invitations and sessions."""
import argparse
import hashlib
import hmac
import os
from pathlib import Path
import sys


def access_token(secret, study_id):
    return hmac.new(secret, ('researcher-link:' + study_id).encode(), hashlib.sha256).hexdigest()


def access_url(base, secret, study_id):
    # Fragments stay in the browser until exchanged via POST, outside access logs.
    return base.rstrip('/') + '/admin/#access=' + access_token(secret, study_id)


def main():
    parser = argparse.ArgumentParser(description='Show the researcher-only link in a private terminal.')
    parser.add_argument('--out', type=Path, required=True, help='Existing study results directory')
    parser.add_argument('--url', required=True, help='Study origin, e.g. https://your-domain.ngrok-free.dev')
    args = parser.parse_args()
    secret = os.environ.get('STUDY_SECRET', '')
    if len(secret) < 32 or not sys.stdout.isatty():
        parser.error('Use a private terminal with the running study server\'s STUDY_SECRET; do not redirect to logs.')
    manifest = args.out / 'study.json'
    if not manifest.is_file():
        parser.error('Start the study server once with this results directory first.')
    study_id = hashlib.sha256(manifest.read_bytes()).hexdigest()[:20]
    print(access_url(args.url, secret.encode(), study_id))


if __name__ == '__main__':
    main()
