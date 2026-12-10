"""Saudável só quando o proxy responde E a chave da aplicação já existe no banco."""

import os
import urllib.request

req = urllib.request.Request(
    "http://127.0.0.1:4000/key/info?key=" + os.environ["GATEWAY_APP_KEY"],
    headers={"Authorization": "Bearer " + os.environ["LITELLM_MASTER_KEY"]},
)
urllib.request.urlopen(req, timeout=3)
