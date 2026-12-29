"""Área do cliente da loja rangeltech.net/loja (spec 113): compras, baixar de novo, vitrine e perfil.

O checkout do site (rangeltech-checkout) avisa cada venda aprovada em POST /api/compras (Bearer PRODUCTS_API_TOKEN) com
o pedido, o cliente e os itens (nome + link da página de entrega). Comprar o mesmo produto de novo é permitido: cada
pedido é uma linha. A vitrine lê o catálogo público do site (/loja/catalogo.json), com cache de 1 h."""
import hmac
import json
import os
import time
import urllib.request

from fastapi import HTTPException, Request

from . import core, db, extras

SITE = os.environ.get("LOJA_SITE", "https://rangeltech.net").rstrip("/")
UTM = "utm_source=area_cliente&utm_medium=vitrine"
PERFIL = [("phone", "WhatsApp"), ("empresa", "Empresa"), ("cargo", "Cargo ou área"), ("cidade", "Cidade e UF"),
          ("objetivo", "O que você quer resolver com IA")]
# quem não comprou nada na loja (aluno da mentoria) vê estes primeiro
PADRAO = ["ia-no-seu-negocio", "engenharia-de-ia", "kit-dono-de-negocio", "atendimento-omnicanal-ia"]
_CAT = {"t": 0.0, "d": None}


def _bearer(request):
    tok = extras.PRODUCTS_API_TOKEN
    if not tok:
        raise HTTPException(503, "api_desativada")
    got = request.headers.get("authorization", "")
    if not got.lower().startswith("bearer ") or not hmac.compare_digest(got[7:].strip(), tok):
        raise HTTPException(401, "token_invalido")


def catalogo():
    if _CAT["d"] is not None and time.time() - _CAT["t"] < 3600:
        return _CAT["d"]
    try:
        r = urllib.request.Request(SITE + "/loja/catalogo.json", headers={"User-Agent": "ai-aluno/1"})
        d = json.load(urllib.request.urlopen(r, timeout=5))
        if isinstance(d, dict) and isinstance(d.get("produtos"), dict):
            _CAT.update(t=time.time(), d=d)
    except Exception as e:  # noqa: BLE001  site fora: tenta de novo em 5 min, a página abre sem vitrine
        _CAT["t"] = time.time() - 3300
        core.audit(None, "loja_catalogo_falhou", SITE, str(e)[:200])
    return _CAT["d"] or {"produtos": {}, "mentoria": None}


def compras(uid):
    out = []
    for r in db.q("SELECT * FROM loja_compras WHERE user_id=? ORDER BY created_at DESC", (uid,)):
        try:
            r["itens"] = json.loads(r["itens"] or "[]")
        except ValueError:
            r["itens"] = []
        out.append(r)
    out.sort(key=lambda r: r["status"] != "ativa")  # ativas primeiro, cada grupo do mais novo ao mais antigo
    return out


def _tem(cs):
    s = set()
    for c in cs:
        if c["status"] == "ativa":
            s.add(c["slug"])
            s.update(i.get("slug", "") for i in c["itens"])
    return s


def vitrine(u, cs=None, n=3):
    cat = catalogo()["produtos"]
    cs = compras(u["id"]) if cs is None else cs
    tem = _tem(cs)
    fila = []
    for c in cs:
        for s in [c["slug"]] + [i.get("slug", "") for i in c["itens"]]:
            fila += (cat.get(s) or {}).get("relacionados", [])
            k = (cat.get(s) or {}).get("kit")
            if k:
                fila.append(k)
    fila += PADRAO + list(cat)
    out, vistos = [], set()
    for s in fila:
        p = cat.get(s)
        if not p or s in tem or s in vistos:
            continue
        if p.get("itens") and tem.issuperset(p["itens"]):
            continue
        vistos.add(s)
        out.append({**p, "slug": s, "link": f"{SITE}{p['url']}?{UTM}&utm_content={s}", "img_url": SITE + p.get("img", "")})
        if len(out) >= n:
            break
    return out


def mentoria(u):
    m = catalogo().get("mentoria")
    if not m or u["role"] != "aluno" or extras.has_support(u):
        return None
    return {**m, "link": f"{SITE}{m['url']}?{UTM}&utm_content=mentoria"}


def perfil_pct(u):
    campos = [u.get(c) for c, _ in PERFIL]
    return int(round(100 * sum(1 for v in campos if (v or "").strip()) / len(campos)))


def contexto(u):
    cs = compras(u["id"])
    return {"compras": cs, "vitrine": vitrine(u, cs), "mentoria_oferta": mentoria(u), "perfil_pct": perfil_pct(u)}


def registrar(j):
    """Grava a compra e garante a conta. Devolve (resultado, novo_usuario)."""
    pedido = str(j.get("pedido") or "").strip()[:80]
    cli = j.get("cliente") or {}
    email = str(cli.get("email") or "").strip().lower()[:200]
    if not pedido or not core.EMAIL_RE.match(email):
        raise HTTPException(400, "pedido_ou_email_invalido")
    if db.one("SELECT 1 AS ok FROM loja_compras WHERE pedido=?", (pedido,)):
        return "duplicado", False
    cpf = core.only_digits(cli.get("cpf") or "")
    cpf = cpf if len(cpf) in (11, 14) else ""
    fone = core.only_digits(cli.get("telefone") or "")[:15]
    usr = (db.one("SELECT * FROM users WHERE cpf=? AND active=1 ORDER BY id LIMIT 1", (cpf,)) if cpf else None) \
        or db.one("SELECT * FROM users WHERE email=?", (email,))
    nome = str(cli.get("nome") or email.split("@")[0]).strip()[:120]
    senha, novo = "", False
    if not usr:
        senha, novo = extras.senha_temporaria(), True
        uid = db.x("INSERT INTO users(email,name,role,pw_hash,must_change,created_at,cpf,phone) VALUES (?,?,'aluno',?,1,?,?,?)",
                   (email, nome, core.hash_pw(senha), core.iso(core.now()), cpf, fone))
        login = email
    else:
        uid, login, nome = usr["id"], usr["email"], usr["name"]
        if cpf and not usr["cpf"]:
            db.x("UPDATE users SET cpf=? WHERE id=?", (cpf, uid))
        if fone and not usr.get("phone"):
            db.x("UPDATE users SET phone=? WHERE id=?", (fone, uid))
        if not usr["last_login"] and usr["must_change"] and not extras.conta_recente(usr):  # nunca entrou: senha temporária nova no e-mail
            senha = extras.senha_temporaria()
            db.x("UPDATE users SET pw_hash=?, must_change=1 WHERE id=?", (core.hash_pw(senha), uid))
    itens = []
    for i in (j.get("itens") or [])[:40]:
        if isinstance(i, dict) and str(i.get("url") or "").startswith("https://"):
            itens.append({"slug": str(i.get("slug") or "")[:80], "nome": str(i.get("nome") or "")[:160], "url": str(i["url"])[:400]})
    try:
        valor = float(j.get("valor") or 0)
    except (TypeError, ValueError):
        valor = 0.0
    db.x("INSERT OR IGNORE INTO loja_compras(pedido,user_id,slug,nome,valor,itens,status,created_at) VALUES (?,?,?,?,?,?,'ativa',?)",
         (pedido, uid, str(j.get("slug") or "")[:80], str(j.get("nome") or "")[:160], valor, json.dumps(itens, ensure_ascii=False), core.iso(core.now())))
    core.audit(None, "loja_compra", f"user:{uid}", pedido)
    cpf_user = cpf or (usr["cpf"] if usr else "")
    if usr and not senha and extras.conta_recente(usr):  # a conta nasceu há minutos pelo outro webhook: o e-mail com a senha já saiu
        return "registrado", novo
    assunto, html, texto = extras.render_email("acesso", nome=nome.split(" ")[0], produto=str(j.get("nome") or "sua compra"), login=login,
                                               cpf_fmt=extras.fmt_cpf(cpf_user) if cpf_user else "", senha_temporaria=senha, loja=True,
                                               link_login=f"{extras.PUBLIC_URL}/login", link_esqueci=f"{extras.PUBLIC_URL}/esqueci-senha")
    extras.notify_buyer(email, nome, fone, texto, html, assunto)
    return "registrado", novo


def setup(app, me, page, form, back):
    @app.post("/api/compras")
    async def api_compras(request: Request):
        _bearer(request)
        try:
            j = json.loads(await request.body() or b"{}")
        except ValueError:
            raise HTTPException(400, "json_invalido")
        if not isinstance(j, dict):
            raise HTTPException(400, "json_invalido")
        res, novo = registrar(j)
        return {"ok": True, "resultado": res, "novo_usuario": novo}

    @app.post("/api/compras/{pedido}/estorno")
    def api_estorno(request: Request, pedido: str):
        _bearer(request)
        n = db.one("SELECT user_id FROM loja_compras WHERE pedido=?", (pedido[:80],))
        if not n:
            return {"ok": True, "resultado": "sem_compra"}
        db.x("UPDATE loja_compras SET status='estornada' WHERE pedido=?", (pedido[:80],))
        core.audit(None, "loja_estorno", f"user:{n['user_id']}", pedido[:80])
        return {"ok": True, "resultado": "estornada"}

    @app.get("/compras")
    def minhas_compras(request: Request):
        u = me(request)
        return page(request, "compras.html", u, site=SITE, campos=PERFIL, **contexto(u))

    @app.post("/perfil/dados")
    async def perfil_dados(request: Request):
        u = me(request)
        f = await form(request, u)
        vals = [(f.get(c) or "").strip()[:200] for c, _ in PERFIL]
        nome = (f.get("name") or "").strip()[:120] or u["name"]
        db.x("UPDATE users SET name=?, " + ", ".join(f"{c}=?" for c, _ in PERFIL) + " WHERE id=?", (nome, *vals, u["id"]))
        core.audit(u["id"], "perfil_dados", f"user:{u['id']}")
        volta = f.get("volta") if f.get("volta") in ("/", "/compras", "/perfil") else "/perfil"
        return back(volta, ok="Perfil atualizado. Obrigado!")
