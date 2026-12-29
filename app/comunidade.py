"""Comunidade Rangel Tech Pro (spec 123 §7.4): assinatura mensal/anual pela Cakto liberando o acervo numa trilha mês a mês.

Acesso
- Assinante: a tabela `assinaturas` guarda o início e até quando está pago (`ate` = próxima cobrança da Cakto + folga).
  Cancelou: o acesso vai até o fim do período pago. Estorno/chargeback: termina na hora.
- Mentorado (planos 1, 2 e 4) tem a comunidade inteira dentro da mentoria. Admin vê tudo.
Trilha
- Mês 1 liberado na entrada; a cada 30 dias de assinatura libera o próximo. No anual a trilha começa com 3 meses.
- Itens (`comunidade_itens`) chegam pela API com Bearer (o link de entrega nunca vai para o git).
- Abrir um item conta como visto: 20 pontos de XP e conquistas da comunidade."""
import json
import os
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from . import core, db

PLANO = 3                      # Comunidade Rangel Tech Pro
PLANOS_COM_COMUNIDADE = (1, 2, 4)  # mentorias incluem a comunidade
MAX_MES = 6
DIAS_MES = 30
FOLGA = timedelta(days=3)      # a Cakto tenta cobrar de novo por uns dias antes de desistir
XP_ITEM = 20
SITE = os.environ.get("LOJA_SITE", "https://rangeltech.net").rstrip("/")
OFERTAS_ANUAIS = {x.strip() for x in os.environ.get("COMUNIDADE_OFERTAS_ANUAIS", "6ubv3fk").split(",") if x.strip()}
MESES = {
    1: ("IA no seu dia a dia", "Prompts, agentes prontos, Claude Code e o primeiro sistema."),
    2: ("IA vendendo e atendendo", "Atendimento no WhatsApp, prospecção e documentos."),
    3: ("IA na sua empresa", "Nota fiscal, cobrança por Pix e boleto, números e painéis."),
    4: ("Construa sistemas", "Engenharia de IA, software, bancos de dados e publicar app."),
    5: ("Mídia e conteúdo", "Vídeo, imagem, voz e cortes com IA."),
    6: ("Nível avançado e novidades", "IA própria, roteador de modelos, automação de navegador e o que sair no mês."),
}
BADGES = [
    ("comunidade-entrou", "Membro da comunidade", "Entrou na Comunidade Rangel Tech Pro.", "users", lambda s: s.get("comunidade_membro")),
    ("comunidade-primeiro", "Mão na massa", "Abriu o primeiro material da trilha.", "zap", lambda s: s.get("comunidade_vistos", 0) >= 1),
    ("comunidade-mes", "Mês fechado", "Abriu todos os materiais de um mês da trilha.", "trophy", lambda s: s.get("comunidade_meses_completos", 0) >= 1),
    ("comunidade-tres", "Três meses de trilha", "Fechou três meses da trilha.", "award", lambda s: s.get("comunidade_meses_completos", 0) >= 3),
    ("comunidade-dez", "Colecionador", "Abriu 10 materiais da trilha.", "flame", lambda s: s.get("comunidade_vistos", 0) >= 10),
]


# ---------------------------------------------------------------- acesso
def assinatura(uid):
    return db.one("SELECT * FROM assinaturas WHERE user_id=?", (uid,))


def _mentorado(user):
    return any(core.has_entitlement(user, "plano", p) for p in PLANOS_COM_COMUNIDADE)


def acesso(user):
    """{'tem', 'fonte', 'meses', 'ate', 'proximo', 'status'}: quantos meses da trilha a pessoa vê agora."""
    if not user:
        return {"tem": False}
    if user["role"] == "admin":
        return {"tem": True, "fonte": "admin", "meses": MAX_MES, "proximo": None, "ate": None, "status": "ativa"}
    agora = core.now()
    a = assinatura(user["id"])
    if a and a["status"] != "estornada" and core.parse(a["ate"]) >= agora:
        dias = max(0, (agora - core.parse(a["inicio"])).days)
        meses = min(MAX_MES, 1 + dias // DIAS_MES + (2 if a["anual"] else 0))
        prox = core.parse(a["inicio"]) + timedelta(days=DIAS_MES * (dias // DIAS_MES + 1)) if meses < MAX_MES else None
        if prox and prox > core.parse(a["ate"]):
            prox = None  # só libera o próximo mês se a assinatura seguir paga até lá
        return {"tem": True, "fonte": "assinatura", "meses": meses, "proximo": prox, "ate": core.parse(a["ate"]), "status": a["status"]}
    if _mentorado(user):
        return {"tem": True, "fonte": "mentoria", "meses": MAX_MES, "proximo": None, "ate": None, "status": "ativa"}
    return {"tem": False, "status": a["status"] if a else ""}


# ---------------------------------------------------------------- webhook da Cakto
def _ate_da_cakto(d):
    """Até quando está pago: próxima cobrança da Cakto + folga; sem a data, o período da recorrência a partir de agora."""
    sub = d.get("subscription") if isinstance(d.get("subscription"), dict) else {}
    prox = sub.get("next_payment_date")
    if prox:
        try:
            dt = datetime.fromisoformat(str(prox).replace("Z", "+00:00"))
            return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)) + FOLGA
        except (ValueError, TypeError):
            pass
    try:
        dias = int(sub.get("recurrence_period") or 0)
    except (TypeError, ValueError):
        dias = 0
    if not dias:
        dias = 365 if _anual(d) else DIAS_MES
    return core.now() + timedelta(days=dias) + FOLGA


def _anual(d):
    sub = d.get("subscription") if isinstance(d.get("subscription"), dict) else {}
    try:
        if int(sub.get("recurrence_period") or 0) >= 360:
            return True
    except (TypeError, ValueError):
        pass
    return str((d.get("offer") or {}).get("id") or "") in OFERTAS_ANUAIS


def ativar(uid, d, oid):
    """Compra aprovada, assinatura criada ou renovada. Devolve True se a pessoa já era assinante ativa (renovação)."""
    agora = core.now()
    ate = _ate_da_cakto(d)
    a = assinatura(uid)
    sub_id = str(((d.get("subscription") or {}) if isinstance(d.get("subscription"), dict) else {}).get("id") or "")[:80]
    if a and a["status"] != "estornada" and core.parse(a["ate"]) >= agora:
        novo_ate = max(core.parse(a["ate"]), ate)
        db.x("UPDATE assinaturas SET ate=?, status='ativa', anual=?, sub_id=CASE WHEN ?='' THEN sub_id ELSE ? END, atualizado=? WHERE user_id=?",
             (core.iso(novo_ate), 1 if (a["anual"] or _anual(d)) else 0, sub_id, sub_id, core.iso(agora), uid))
        renovou = True
    elif a:  # voltou depois de vencer: recomeça a trilha do mês 1 (o que já viu continua marcado)
        db.x("UPDATE assinaturas SET inicio=?, ate=?, status='ativa', anual=?, sub_id=?, atualizado=? WHERE user_id=?",
             (core.iso(agora), core.iso(ate), 1 if _anual(d) else 0, sub_id, core.iso(agora), uid))
        renovou = False
        novo_ate = ate
    else:
        db.x("INSERT INTO assinaturas(user_id,inicio,ate,anual,status,sub_id,atualizado) VALUES (?,?,?,?, 'ativa', ?, ?)",
             (uid, core.iso(agora), core.iso(ate), 1 if _anual(d) else 0, sub_id, core.iso(agora)))
        renovou = False
        novo_ate = ate
    # o plano também fica nas liberações (admin vê), com a mesma validade
    ent = db.one("SELECT id FROM entitlements WHERE user_id=? AND resource_type='plano' AND resource_id=? AND status='active'", (uid, PLANO))
    if ent:
        db.x("UPDATE entitlements SET ends_at=? WHERE id=?", (core.iso(novo_ate), ent["id"]))
    else:
        core.grant(uid, "plano", PLANO, "cakto_purchase", None, f"pedido {oid}", ends_at=core.iso(novo_ate))
    return renovou


def marcar(uid, status):
    """Cancelada (acesso até o fim do período pago), atrasada (cobrança recusada) ou estornada (termina agora)."""
    a = assinatura(uid)
    if not a:
        return "sem_assinatura"
    agora = core.iso(core.now())
    if status == "estornada":
        db.x("UPDATE assinaturas SET status='estornada', ate=?, atualizado=? WHERE user_id=?", (agora, agora, uid))
        for e in db.q("SELECT id FROM entitlements WHERE user_id=? AND resource_type='plano' AND resource_id=? AND status='active'", (uid, PLANO)):
            core.revoke(e["id"], None, "estorno da comunidade")
    else:
        db.x("UPDATE assinaturas SET status=?, atualizado=? WHERE user_id=?", (status, agora, uid))
    return status


# ---------------------------------------------------------------- trilha
def itens():
    return db.q("SELECT * FROM comunidade_itens WHERE ativo=1 ORDER BY mes, ordem, id")


def vistos(uid):
    return {r["item_id"] for r in db.q("SELECT item_id FROM comunidade_vistos WHERE user_id=?", (uid,))}


def trilha(user, ac=None):
    ac = ac or acesso(user)
    vs = vistos(user["id"])
    por_mes = {m: [] for m in MESES}
    for it in itens():
        por_mes.setdefault(min(max(int(it["mes"] or 1), 1), MAX_MES), []).append({**it, "visto": it["id"] in vs})
    out = []
    for m in sorted(por_mes):
        lst = por_mes[m]
        liberado = ac.get("tem") and m <= ac.get("meses", 0)
        feitos = sum(1 for i in lst if i["visto"])
        out.append({"mes": m, "titulo": MESES.get(m, ("Novidades", ""))[0], "sub": MESES.get(m, ("", ""))[1], "itens": lst, "liberado": liberado,
                    "feitos": feitos, "total": len(lst), "completo": bool(lst) and feitos == len(lst),
                    "proximo": not liberado and ac.get("tem") and m == ac.get("meses", 0) + 1})
    return out


def stats(user):
    """Números da comunidade para conquistas e XP (entra em extras.stats)."""
    ac = acesso(user)
    if not ac.get("tem") or ac.get("fonte") == "admin":
        return {"comunidade_membro": False, "comunidade_vistos": 0, "comunidade_meses_completos": 0}
    tr = trilha(user, ac)
    return {"comunidade_membro": ac.get("fonte") == "assinatura", "comunidade_vistos": sum(t["feitos"] for t in tr if t["liberado"]),
            "comunidade_meses_completos": sum(1 for t in tr if t["liberado"] and t["completo"])}


def _bearer(request):
    from . import extras
    tok = extras.PRODUCTS_API_TOKEN
    import hmac
    if not tok:
        raise HTTPException(503, "api_desativada")
    got = request.headers.get("authorization", "")
    if not got.lower().startswith("bearer ") or not hmac.compare_digest(got[7:].strip(), tok):
        raise HTTPException(401, "token_invalido")


def upsert_itens(lista):
    n = 0
    for i in lista[:300]:
        if not isinstance(i, dict):
            continue
        slug = str(i.get("slug") or "").strip()[:80]
        url = str(i.get("url") or "").strip()[:500]
        if not slug or not url.startswith("https://"):
            continue
        vals = (str(i.get("nome") or slug)[:160], str(i.get("resumo") or "")[:400], url, int(i.get("mes") or 1), int(i.get("ordem") or 0),
                str(i.get("tipo") or "pacote")[:20], 1 if i.get("novidade") else 0, 0 if i.get("ativo") is False else 1)
        if db.one("SELECT 1 AS ok FROM comunidade_itens WHERE slug=?", (slug,)):
            db.x("UPDATE comunidade_itens SET nome=?, resumo=?, url=?, mes=?, ordem=?, tipo=?, novidade=?, ativo=? WHERE slug=?", (*vals, slug))
        else:
            db.x("INSERT INTO comunidade_itens(nome,resumo,url,mes,ordem,tipo,novidade,ativo,slug,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                 (*vals, slug, core.iso(core.now())))
        n += 1
    return n


# ---------------------------------------------------------------- rotas
def setup(app, me, page, form, back):
    @app.post("/api/comunidade/itens")
    async def api_itens(request: Request):
        _bearer(request)
        try:
            j = json.loads(await request.body() or b"[]")
        except ValueError:
            raise HTTPException(400, "json_invalido")
        lista = j.get("itens") if isinstance(j, dict) else j
        if not isinstance(lista, list):
            raise HTTPException(400, "json_invalido")
        return {"ok": True, "gravados": upsert_itens(lista)}

    @app.get("/comunidade", response_class=HTMLResponse)
    def pagina(request: Request):
        u = me(request)
        ac = acesso(u)
        tr = trilha(u, ac)
        liberados = [i for t in tr if t["liberado"] for i in t["itens"]]
        feitos = sum(1 for i in liberados if i["visto"])
        pct = round(100 * feitos / len(liberados)) if liberados else 0
        seguir = next((i for i in liberados if not i["visto"]), None)
        iso = lambda dt: core.iso(dt) if dt else ""  # noqa: E731
        return page(request, "comunidade.html", u, ac=ac, ate=iso(ac.get("ate")), prox=iso(ac.get("proximo")), trilha=tr, feitos=feitos,
                    total_lib=len(liberados), pct=pct, seguir=seguir,
                    xp_item=XP_ITEM, assinar=f"{SITE}/loja/comunidade/?utm_source=area_aluno&utm_medium=comunidade")

    @app.get("/comunidade/abrir/{item_id}")
    def abrir(request: Request, item_id: int):
        u = me(request)
        it = db.one("SELECT * FROM comunidade_itens WHERE id=? AND ativo=1", (item_id,))
        if not it:
            raise HTTPException(404, "Material não encontrado.")
        ac = acesso(u)
        if not ac.get("tem") or int(it["mes"] or 1) > ac.get("meses", 0):
            return back("/comunidade", erro="Esse material ainda está fechado. Ele libera no mês dele da trilha.")
        if u["role"] != "admin":
            db.x("INSERT OR IGNORE INTO comunidade_vistos(user_id,item_id,at) VALUES (?,?,?)", (u["id"], item_id, core.iso(core.now())))
        core.audit(u["id"], "comunidade_abrir", f"item:{item_id}")
        return RedirectResponse(it["url"], 303)
