#!/bin/sh
# Wegwerf: baut lokal.html (nie committen) mit eingebetteten Kennungen aus lokal.js
python3 - <<'P'
s=open('index.html').read().replace('<script src="lokal.js"></script>','<script>'+open('lokal.js').read()+'</script>')
open('lokal.html','w').write(s)
P
