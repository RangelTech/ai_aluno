"""Teste de ponta a ponta da Comunidade (spec 123 §7.4): assinatura pela Cakto, trilha mês a mês, renovação, cancelamento,
estorno, plano anual, mentoria incluindo a comunidade, XP/conquistas e a senha que não pode ser trocada por um segundo webhook.
Uso (mesma receita Docker do e2e_funil.py, com CAKTO_SECRET=seg-teste): python scripts/e2e_comunidade.py http://localhost:8099 'Master#2026' tok-teste
O teste mexe no banco pelo `docker exec aluno-pg psql` para simular a passagem do tempo."""
import http.cookiejar, json, re, subprocess, sys, urllib.error, urllib.parse, urllib.request, uuid
from datetime import datetime, timedelta, timezone

URL, SENHA, TOK = sys.argv[1].rstrip("/"), sys.argv[2], (sys.argv[3] if len(sys.argv) > 3 else "tok-teste")
SEG = "seg-teste"
COM, GRUPO, ANUAL = "03858504-8232-4a9c-9a45-1245c248ad45", "f5ef8de1-68c1-4035-83cb-6aba9f714b8e", "6ubv3fk"
falhas = []


def ok(c, msg):
    print(("ok   " if c else "FALHA") + " " + msg)
    if not c:
        falhas.append(msg)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def sessao():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect)


def req(op, method, path, data=None, form=None, headers=None):
    h = {"User-Agent": "e2e"}
    h.update(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode(); h["Content-Type"] = "application/json"
    if form is not None:
        body = urllib.parse.urlencode(form).encode(); h["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        r = op.open(urllib.request.Request(URL + path, data=body, headers=h, method=method), timeout=30)
        return r.status, r.read().decode("utf-8", "replace"), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), dict(e.headers)


def sql(q):
    r = subprocess.run(["docker", "exec", "-i", "aluno-pg", "psql", "-U", "aluno", "-d", "aluno", "-tA", "-c", q], capture_output=True, text=True)
    return r.stdout.strip()


ANON = sessao()


def evento(ev, produto, email, nome="Cliente Teste", cpf="", oferta="cqswv98", dias=30, oid=None):
    prox = (datetime.now(timezone.utc) + timedelta(days=dias)).isoformat()
    d = {"id": oid or str(uuid.uuid4()), "refId": "R1", "status": "paid", "amount": 97, "offer": {"id": oferta, "price": 97},
         "product": {"id": produto, "name": "x", "type": "subscription"}, "customer": {"name": nome, "email": email, "phone": "62999990000", "docNumber": cpf},
         "subscription": {"id": "sub-" + email, "status": "active", "next_payment_date": prox, "recurrence_period": dias}}
    s, b, _ = req(ANON, "POST", "/webhooks/cakto", {"secret": SEG, "event": ev, "data": d})
    try:
        return s, json.loads(b)
    except ValueError:
        return s, b


def entra(email, senha="Senha#Teste1"):
    hsh = subprocess.run(["docker", "exec", "aluno-dev", "python", "-c", f"import bcrypt;print(bcrypt.hashpw(b'{senha}',bcrypt.gensalt(4)).decode())"],
                         capture_output=True, text=True).stdout.strip()
    sql(f"UPDATE users SET pw_hash='{hsh}', must_change=0, last_login='2026-12-01T00:00:00Z' WHERE email='{email}'")
    op = sessao()
    s, b, h = req(op, "POST", "/login", form={"email": email, "password": senha})
    ok(s in (302, 303), f"login {email}")
    return op


# ---- admin: produtos ligados aos planos e itens da trilha
adm = sessao()
s, b, h = req(adm, "POST", "/login", form={"email": "lucas@rangeltech.net", "password": SENHA})
ok(s in (302, 303), "login do admin")
s, b, _ = req(adm, "GET", "/admin/produtos")
csrf = re.search(r'name="csrf" value="([^"]+)"', b).group(1)
for pid, lab, plan in ((COM, "Comunidade Rangel Tech Pro", 3), (GRUPO, "Mentoria em grupo", 4)):
    s, b, h = req(adm, "POST", "/admin/produtos", form={"csrf": csrf, "produto": pid, "label": lab, "plan": str(plan), "price": "97,00"})
    ok(s == 303 and "salvo" in urllib.parse.unquote(h.get("location", "")), f"produto {lab} -> plano {plan}")
s, b, _ = req(adm, "GET", "/admin/produtos")
ok("Comunidade Rangel Tech Pro" in b and "Mentoria em grupo" in b, "admin lista os planos novos")

itens = json.load(open(__file__.replace("e2e_comunidade.py", "comunidade_itens.json"), encoding="utf-8"))
s, b, _ = req(ANON, "POST", "/api/comunidade/itens", {"itens": [{**i, "url": f"https://exemplo.com/{i['slug']}"} for i in itens]})
ok(s == 401, "API de itens exige token")
s, b, _ = req(ANON, "POST", "/api/comunidade/itens", {"itens": [{**i, "url": f"https://exemplo.com/{i['slug']}"} for i in itens]}, headers={"Authorization": "Bearer " + TOK})
ok(s == 200 and json.loads(b)["gravados"] == len(itens), f"{len(itens)} itens gravados")
s, b, _ = req(ANON, "POST", "/api/comunidade/itens", {"itens": [{**itens[0], "url": f"https://exemplo.com/{itens[0]['slug']}"}]}, headers={"Authorization": "Bearer " + TOK})
ok(sql("SELECT COUNT(*) FROM comunidade_itens") == str(len(itens)), "regravar não duplica")
ids = {r.split("|")[0]: int(r.split("|")[1]) for r in sql("SELECT slug||'|'||id FROM comunidade_itens").splitlines()}

# ---- quem não assina vê o convite
s, b, _ = req(adm, "GET", "/comunidade")
ok(s == 200 and "Visão de administrador" in b, "admin vê tudo")

# ---- assinatura mensal
A = "ana.com@example.com"
s, r = evento("purchase_approved", COM, A, "Ana Comunidade", "52998224725")
ok(s == 200 and r.get("results") == ["liberado"] if isinstance(r, dict) and "results" in r else s == 200, f"compra aprovada libera ({r})")
ok(sql(f"SELECT status||'|'||anual FROM assinaturas a JOIN users u ON u.id=a.user_id WHERE u.email='{A}'") == "ativa|0", "assinatura ativa, mensal")
ok(sql(f"SELECT COUNT(*) FROM entitlements e JOIN users u ON u.id=e.user_id WHERE u.email='{A}' AND resource_type='plano' AND resource_id=3 AND status='active' AND ends_at IS NOT NULL") == "1",
   "plano 3 nas liberações, com validade")
op = entra(A)
s, b, _ = req(op, "GET", "/comunidade")
ok(s == 200 and "<b>1</b>" in b and "Libera em" in b and "100 prompts" in b, "mês 1 liberado e mês 2 com data")
ok(b.count('href="/comunidade/abrir/') == 4 + 1, "só os 4 materiais do mês 1 abrem (+ botão continuar)")
s, b, h = req(op, "GET", f"/comunidade/abrir/{ids['prompts']}")
ok(s == 303 and h.get("location") == "https://exemplo.com/prompts", "abrir item do mês 1 leva ao material")
s, b, h = req(op, "GET", f"/comunidade/abrir/{ids['atendimento-omnicanal-ia']}")
ok(s == 303 and "/comunidade" in h.get("location", "") and "erro" in h.get("location", ""), "item do mês 2 continua fechado")
s, b, _ = req(op, "GET", "/conquistas")
ok("Membro da comunidade" in b and "Mão na massa" in b, "conquistas da comunidade aparecem")
s, b, _ = req(op, "GET", "/comunidade")
ok("1 de 4 materiais" in b and "Aberto" in b, "progresso conta o material aberto")
for sl in ("claude", "agentes9", "ia-no-seu-negocio"):
    req(op, "GET", f"/comunidade/abrir/{ids[sl]}")
s, b, _ = req(op, "GET", "/comunidade")
ok("Mês fechado" in b, "mês 1 fechado")
s, b, _ = req(op, "GET", "/conquistas")
ok(re.search(r"Mês fechado.*?Conquistada", b, re.S) is not None, "conquista Mês fechado")
pts = re.search(r"<b>(\d+) pontos</b>", b)
ok(pts and int(pts.group(1)) >= 4 * 20 + 100, f"XP soma os materiais e o mês ({pts.group(1) if pts else '?'})")

# ---- passa 31 dias: libera o mês 2
sql(f"UPDATE assinaturas SET inicio=to_char(now() at time zone 'utc' - interval '31 days','YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"') WHERE user_id=(SELECT id FROM users WHERE email='{A}')")
s, b, _ = req(op, "GET", "/comunidade")
ok("<b>2</b>" in b, "depois de 30 dias: mês 2")
s, b, h = req(op, "GET", f"/comunidade/abrir/{ids['atendimento-omnicanal-ia']}")
ok(s == 303 and h.get("location", "").startswith("https://exemplo.com/"), "item do mês 2 abre")

# ---- renovação estende, não duplica
antes = sql(f"SELECT ate FROM assinaturas WHERE user_id=(SELECT id FROM users WHERE email='{A}')")
s, r = evento("subscription_renewed", COM, A, dias=60)
depois = sql(f"SELECT ate FROM assinaturas WHERE user_id=(SELECT id FROM users WHERE email='{A}')")
ok(r.get("results") == ["renovado"] and depois > antes, f"renovação estende a validade ({r})")
s, r = evento("purchase_approved", COM, A, dias=60)
ok(r.get("results") == ["renovado"], "cobrança da renovação: sem novo e-mail de acesso")
ok(sql(f"SELECT COUNT(*) FROM entitlements e JOIN users u ON u.id=e.user_id WHERE u.email='{A}' AND resource_type='plano' AND resource_id=3 AND status='active'") == "1",
   "continua 1 liberação do plano")

# ---- cancelou: acesso até o fim do período
s, r = evento("subscription_canceled", COM, A)
ok(r.get("results") == ["cancelada"], "cancelamento registrado")
s, b, _ = req(op, "GET", "/comunidade")
ok("Assinatura cancelada" in b and "<b>2</b>" in b, "cancelada segue com acesso até o fim do período")
# ---- venceu
sql(f"UPDATE assinaturas SET ate=to_char(now() at time zone 'utc' - interval '1 day','YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"') WHERE user_id=(SELECT id FROM users WHERE email='{A}')")
s, b, _ = req(op, "GET", "/comunidade")
ok("Entrar na comunidade" in b and "terminou" in b, "venceu: volta o convite")
s, b, h = req(op, "GET", f"/comunidade/abrir/{ids['prompts']}")
ok("erro" in h.get("location", ""), "vencida não abre material")
# ---- voltou: recomeça
s, r = evento("purchase_approved", COM, A)
s, b, _ = req(op, "GET", "/comunidade")
ok("<b>1</b>" in b and "Mês fechado" in b, "voltou: mês 1 de novo, com o que já abriu marcado")
# ---- estorno corta na hora
s, r = evento("refund", COM, A)
s, b, _ = req(op, "GET", "/comunidade")
ok("Entrar na comunidade" in b, "estorno corta o acesso")

# ---- anual começa com 3 meses
B = "bia.anual@example.com"
s, r = evento("purchase_approved", COM, B, "Bia Anual", oferta=ANUAL, dias=365)
opb = entra(B)
s, b, _ = req(opb, "GET", "/comunidade")
ok("<b>3</b>" in b, "anual: 3 meses liberados")

# ---- mentoria em grupo inclui a comunidade
C = "caio.grupo@example.com"
s, r = evento("purchase_approved", GRUPO, C, "Caio Grupo", oferta="t9cgrhr")
opc = entra(C)
s, b, _ = req(opc, "GET", "/comunidade")
ok("A sua mentoria inclui a trilha inteira" in b and "<b>6</b>" in b, "mentoria em grupo: trilha inteira")

# ---- sem nada: convite
D = "davi.semnada@example.com"
s, b, _ = req(ANON, "POST", "/api/compras", {"pedido": "p-davi", "slug": "prompts", "nome": "100 prompts", "valor": 47,
                                             "cliente": {"nome": "Davi Sem", "email": D}, "itens": [{"slug": "prompts", "nome": "100 prompts", "url": "https://exemplo.com/p"}]},
              headers={"Authorization": "Bearer " + TOK})
opd = entra(D)
s, b, _ = req(opd, "GET", "/comunidade")
ok("Entrar na comunidade" in b and "rangeltech.net/loja/comunidade/" in b, "quem não assina vê o convite com link da loja")

# ---- compra com bump chega pelos dois webhooks: a senha do 1º e-mail não pode mudar
E = "eva.bump@example.com"
s, b, _ = req(ANON, "POST", "/api/compras", {"pedido": "p-eva", "slug": "mentoria-grupo--claude", "nome": "Mentoria em grupo + Claude", "valor": 2094,
                                             "cliente": {"nome": "Eva Bump", "email": E}, "itens": [{"slug": "claude", "nome": "Guia", "url": "https://exemplo.com/c"}]},
              headers={"Authorization": "Bearer " + TOK})
h1 = sql(f"SELECT pw_hash FROM users WHERE email='{E}'")
s, r = evento("purchase_approved", GRUPO, E, "Eva Bump", oferta="combo")
h2 = sql(f"SELECT pw_hash FROM users WHERE email='{E}'")
ok(h1 and h1 == h2, "segundo webhook não troca a senha temporária da conta recém-criada")
ok(sql(f"SELECT COUNT(*) FROM entitlements e JOIN users u ON u.id=e.user_id WHERE u.email='{E}' AND resource_type='plano' AND resource_id=4") == "1", "plano da mentoria liberado assim mesmo")

# ---- celular: a página não estoura a largura (classes responsivas presentes)
s, b, _ = req(opb, "GET", "/static/app.css?v=4")
ok(".com-it" in b and "max-width:560px" in b, "CSS da comunidade publicado")

print("\nFALHAS:", len(falhas))
for f in falhas:
    print(" -", f)
sys.exit(1 if falhas else 0)
