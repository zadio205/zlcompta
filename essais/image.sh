#!/bin/bash
# Les captures passent par le journal : @@nom@@base64@@
for f in "$@"; do [ -f "$f" ] && echo "@@$(basename "$f")@@$(base64 < "$f" | tr -d '\r\n')@@"; done; true
