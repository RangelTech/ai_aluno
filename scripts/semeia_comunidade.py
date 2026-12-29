"""Grava a trilha da comunidade na área do aluno (spec 123 §7.4).

Os nomes, meses e a ordem ficam em scripts/comunidade_itens.json (no git). O link de cada material NÃO fica no git: vem do
mapa de entregas do checkout (variável ENTREGAS do rangeltech-checkout, JSON slug -> URL), lido no servidor.
Uso (na VPS): ENTREGAS="$(...)" ALUNO_API_TOKEN=... python semeia_comunidade.py https://user.rangeltech.net [itens.json]
Não imprime nenhum link."""
import json
import os
import sys
import urllib.request
from pathlib import Path

url = sys.argv[1].rstrip("/")
arq = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).with_name("comunidade_itens.json")
entregas = json.loads(os.environ.get("ENTREGAS") or "{}")
tok = os.environ["ALUNO_API_TOKEN"]
itens, faltam = [], []
for i in json.loads(arq.read_text(encoding="utf-8")):
    link = entregas.get(i["slug"])
    if link:
        itens.append({**i, "url": link})
    else:
        faltam.append(i["slug"])
req = urllib.request.Request(url + "/api/comunidade/itens", data=json.dumps({"itens": itens}).encode(), method="POST",
                             headers={"Content-Type": "application/json", "Authorization": "Bearer " + tok, "User-Agent": "semeia/1"})
print(json.load(urllib.request.urlopen(req, timeout=30)), "| sem link:", faltam or "nenhum")
