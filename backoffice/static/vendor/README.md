# HTMX vendored dependency

HTMX **2.0.11**, unmodified minified distribution. No JavaScript build step.

- Distribution: https://cdn.jsdelivr.net/npm/htmx.org@2.0.11/dist/htmx.min.js
- Documentation: https://htmx.org/docs/#installing
- License: [Zero-Clause BSD](HTMX-LICENSE), from https://github.com/bigskysoftware/htmx/blob/v2.0.11/LICENSE
- SHA-384 (hex): `d8e6adcd0cb51fe65dfc822b8ebd5372e0c6a8b5de1e16e8a00c8963529d40c2a7af82d9db6937d4604b7582879958e0`
- Official SRI: `sha384-2OatzQy1H+Zd/IIrjr1TcuDGqLXeHhbooAyJY1KdQMKnr4LZ22k31GBLdYKHmVjg`

The local copy's SHA-384 matches the SRI published in the official documentation.
Only the style-guide role specimen makes HTMX requests in phase 0. It returns
HTML fragments and keeps language/role context in the URL. Native GET forms
provide a full-page fallback. HTMX evaluation and injected indicator CSS are off.
