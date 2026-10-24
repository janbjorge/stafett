Public keys that verify license keys, one `<kid>.pem` (Ed25519) per signing
key. The portal signs with the matching private key (E5). Empty until the
production signing key exists, so no license key verifies yet.
