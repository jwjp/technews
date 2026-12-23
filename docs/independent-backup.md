# Independent feed backup

The `Independent feed backup` workflow runs daily at 00:47 UTC and can be started manually. It reads the validated `feed-data` and `feed-backups` branches and writes gzip files into the separate private `jwjp/technews-backup` repository using a repository-specific deploy key. Existing daily files are never overwritten with different content. The source repository rotates snapshots after 14 days; the private copy accumulates them.

The workflow stores `daily/YYYY-MM-DD.json.gz` and `latest.json.gz`. To inspect a copy, clone the private repository, decompress a chosen daily file, and validate its bytes with `scripts.checkpoint.validate`. To use it locally, write the decompressed bytes to the local articles path returned by `scripts/data_paths.py` and run `python scripts/build_site.py --local`. The private backup shares the GitHub account and provider with the source repository. Keep a separate provider copy for protection against account-wide loss.

The private deploy key is stored in the source repository Actions secret `TECHNEWS_BACKUP_KEY`. Its matching public key is a write deploy key on the backup repository. The workflow verifies GitHub's published Ed25519 SSH host fingerprint before connecting.
