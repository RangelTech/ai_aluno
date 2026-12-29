"""Banco da area do aluno: Postgres unificado (banco `aluno`), spec 115. O SQL continua no dialeto de antes e passa pelo
tradutor do produtos_core. DB_PATH e o SQLite antigo, lido so uma vez para migrar."""
import os
import threading
import time
from contextlib import contextmanager

DATA = os.environ.get("DATA_DIR", "/data")
DB_PATH = os.path.join(DATA, "aluno.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'aluno', pw_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
  must_change INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, last_login TEXT);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, csrf TEXT NOT NULL, expires_at TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS courses (
  id INTEGER PRIMARY KEY, slug TEXT UNIQUE NOT NULL, title TEXT NOT NULL, subtitle TEXT DEFAULT '',
  description TEXT DEFAULT '', published INTEGER NOT NULL DEFAULT 0, position INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS modules (
  id INTEGER PRIMARY KEY, course_id INTEGER NOT NULL, title TEXT NOT NULL, position INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS lessons (
  id INTEGER PRIMARY KEY, module_id INTEGER NOT NULL, title TEXT NOT NULL, description TEXT DEFAULT '',
  position INTEGER NOT NULL DEFAULT 0, video_status TEXT NOT NULL DEFAULT 'none', duration REAL DEFAULT 0,
  error TEXT DEFAULT '', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS assets (
  id INTEGER PRIMARY KEY, course_id INTEGER, title TEXT NOT NULL, description TEXT DEFAULT '',
  filename TEXT NOT NULL, path TEXT NOT NULL, size INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entitlements (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, resource_type TEXT NOT NULL, resource_id INTEGER NOT NULL,
  source TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active', starts_at TEXT, ends_at TEXT,
  granted_by INTEGER, reason TEXT DEFAULT '', created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_ent ON entitlements(user_id, resource_type, resource_id);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, actor_id INTEGER, action TEXT NOT NULL, target TEXT DEFAULT '', detail TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS progress (
  user_id INTEGER NOT NULL, lesson_id INTEGER NOT NULL, seconds REAL NOT NULL DEFAULT 0, completed INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL, PRIMARY KEY (user_id, lesson_id));
CREATE TABLE IF NOT EXISTS mentorias (
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, description TEXT DEFAULT '', mentor_id INTEGER NOT NULL,
  starts_at TEXT NOT NULL, duration_min INTEGER NOT NULL DEFAULT 60, open_before_min INTEGER NOT NULL DEFAULT 10,
  close_after_min INTEGER NOT NULL DEFAULT 30, max_participants INTEGER NOT NULL DEFAULT 5,
  status TEXT NOT NULL DEFAULT 'agendada', record_policy TEXT NOT NULL DEFAULT 'nao', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mentoria_participants (
  mentoria_id INTEGER NOT NULL, user_id INTEGER NOT NULL, PRIMARY KEY (mentoria_id, user_id));
CREATE TABLE IF NOT EXISTS recordings (
  id INTEGER PRIMARY KEY, mentoria_id INTEGER NOT NULL, title TEXT NOT NULL, filename TEXT NOT NULL, path TEXT NOT NULL,
  size INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recording_grants (
  recording_id INTEGER NOT NULL, user_id INTEGER NOT NULL, source TEXT NOT NULL, granted_at TEXT NOT NULL, revoked_at TEXT,
  PRIMARY KEY (recording_id, user_id));
CREATE TABLE IF NOT EXISTS consents (
  id INTEGER PRIMARY KEY, mentoria_id INTEGER NOT NULL, user_id INTEGER NOT NULL, version TEXT NOT NULL, accepted_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS webhook_events (
  event_id TEXT PRIMARY KEY, kind TEXT, received_at TEXT NOT NULL, status TEXT NOT NULL, detail TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS kiwify_products (
  kiwify_id TEXT PRIMARY KEY, course_id INTEGER, asset_id INTEGER);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS badges_earned (
  user_id INTEGER NOT NULL, badge TEXT NOT NULL, earned_at TEXT NOT NULL, seen INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (user_id, badge));
CREATE TABLE IF NOT EXISTS attendance (
  mentoria_id INTEGER NOT NULL, user_id INTEGER NOT NULL, joined_at TEXT NOT NULL, PRIMARY KEY (mentoria_id, user_id));
CREATE TABLE IF NOT EXISTS purchases (
  order_id TEXT PRIMARY KEY, ref TEXT NOT NULL DEFAULT '', user_id INTEGER NOT NULL, product_id TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS access_tokens (
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires_at TEXT NOT NULL, used_at TEXT);
CREATE TABLE IF NOT EXISTS leads (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, email TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '',
  cpf TEXT NOT NULL DEFAULT '', product_id TEXT NOT NULL DEFAULT '', order_id TEXT NOT NULL DEFAULT '', user_id INTEGER,
  created_at TEXT NOT NULL, etapa INTEGER NOT NULL DEFAULT 0, last_touch_at TEXT, status TEXT NOT NULL DEFAULT 'aberto', stop_reason TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS ix_leads_status ON leads(status, kind);
CREATE TABLE IF NOT EXISTS touches (
  id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL, step INTEGER NOT NULL, channel TEXT NOT NULL, sent_at TEXT NOT NULL, ok INTEGER NOT NULL DEFAULT 0, detail TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS optouts (email TEXT PRIMARY KEY, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS certificates (
  id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, user_id INTEGER NOT NULL, course_id INTEGER NOT NULL,
  student_name TEXT NOT NULL, course_title TEXT NOT NULL, minutes INTEGER NOT NULL DEFAULT 0, pct INTEGER NOT NULL DEFAULT 0,
  issued_at TEXT NOT NULL, UNIQUE (user_id, course_id));
CREATE TABLE IF NOT EXISTS loja_compras (
  pedido TEXT PRIMARY KEY, user_id INTEGER NOT NULL, slug TEXT NOT NULL DEFAULT '', nome TEXT NOT NULL DEFAULT '', valor REAL NOT NULL DEFAULT 0,
  itens TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'ativa', created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_loja_user ON loja_compras(user_id, created_at);
CREATE TABLE IF NOT EXISTS assinaturas (
  user_id INTEGER PRIMARY KEY, inicio TEXT NOT NULL, ate TEXT NOT NULL, anual INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'ativa',
  sub_id TEXT NOT NULL DEFAULT '', atualizado TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS comunidade_itens (
  id INTEGER PRIMARY KEY, slug TEXT UNIQUE NOT NULL, nome TEXT NOT NULL, resumo TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
  mes INTEGER NOT NULL DEFAULT 1, ordem INTEGER NOT NULL DEFAULT 0, tipo TEXT NOT NULL DEFAULT 'pacote', novidade INTEGER NOT NULL DEFAULT 0,
  ativo INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS comunidade_vistos (user_id INTEGER NOT NULL, item_id INTEGER NOT NULL, at TEXT NOT NULL, PRIMARY KEY (user_id, item_id));
"""

# colunas acrescentadas depois do SCHEMA (aplicadas se faltarem)
MIGRATIONS = [
    ("users", "photo", "ALTER TABLE users ADD COLUMN photo TEXT NOT NULL DEFAULT ''"),
    ("users", "cpf", "ALTER TABLE users ADD COLUMN cpf TEXT NOT NULL DEFAULT ''"),
    ("users", "phone", "ALTER TABLE users ADD COLUMN phone TEXT NOT NULL DEFAULT ''"),
    ("users", "empresa", "ALTER TABLE users ADD COLUMN empresa TEXT NOT NULL DEFAULT ''"),
    ("users", "cargo", "ALTER TABLE users ADD COLUMN cargo TEXT NOT NULL DEFAULT ''"),
    ("users", "cidade", "ALTER TABLE users ADD COLUMN cidade TEXT NOT NULL DEFAULT ''"),
    ("users", "objetivo", "ALTER TABLE users ADD COLUMN objetivo TEXT NOT NULL DEFAULT ''"),
    ("kiwify_products", "price", "ALTER TABLE kiwify_products ADD COLUMN price REAL NOT NULL DEFAULT 0"),
    ("kiwify_products", "description", "ALTER TABLE kiwify_products ADD COLUMN description TEXT NOT NULL DEFAULT ''"),
    ("kiwify_products", "hidden", "ALTER TABLE kiwify_products ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0"),
    ("kiwify_products", "pay_url", "ALTER TABLE kiwify_products ADD COLUMN pay_url TEXT NOT NULL DEFAULT ''"),
    ("kiwify_products", "downsell_id", "ALTER TABLE kiwify_products ADD COLUMN downsell_id TEXT NOT NULL DEFAULT ''"),
    ("kiwify_products", "label", "ALTER TABLE kiwify_products ADD COLUMN label TEXT NOT NULL DEFAULT ''"),
    ("kiwify_products", "plan", "ALTER TABLE kiwify_products ADD COLUMN plan INTEGER NOT NULL DEFAULT 0"),
    ("kiwify_products", "all_courses", "ALTER TABLE kiwify_products ADD COLUMN all_courses INTEGER NOT NULL DEFAULT 0"),
    ("kiwify_products", "support", "ALTER TABLE kiwify_products ADD COLUMN support INTEGER NOT NULL DEFAULT 0"),
]


_BANCO = None
_TRAVA = threading.RLock()


def _url():
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        raise RuntimeError("DATABASE_URL vazia: a area do aluno grava tudo no Postgres unificado (spec 115)")
    return url


def banco():
    """Conexao unica com o Postgres unificado (banco `aluno`, schema public), pelo mesmo tradutor de SQL dos produtos."""
    global _BANCO
    with _TRAVA:
        if _BANCO is None:
            from produtos_core.banco_pg import Banco
            _BANCO = Banco(_url(), "public", SCHEMA)
        return _BANCO


def _args(args):
    # o SQLite aceitava True/False em coluna INTEGER; o Postgres nao compara integer com boolean
    if isinstance(args, dict):                 # parametros com nome (:u, :n)
        return {k: int(v) if isinstance(v, bool) else v for k, v in args.items()}
    return tuple(int(a) if isinstance(a, bool) else a for a in args)


def _rodar(fn):
    """Executa; se a conexao caiu (Postgres reiniciou), reabre uma vez e repete."""
    global _BANCO
    import psycopg
    try:
        return fn(banco())
    except (psycopg.OperationalError, psycopg.InterfaceError):
        with _TRAVA:
            try:
                if _BANCO is not None:
                    _BANCO.fechar()
            except Exception:
                pass
            _BANCO = None
        return fn(banco())


@contextmanager
def conn():
    with banco().tx() as c:
        yield c


def _migrar_sqlite():
    """Copia o aluno.db antigo para o Postgres (ids originais) e confere a contagem de cada tabela. Repetivel ate dar
    certo (cada tabela e apagada e copiada de novo). Depois do sucesso grava a marca `migrado_sqlite` em settings e
    guarda o arquivo com outro nome: com a marca, nunca mais copia (um SQLite novo de um rollback nao sobrescreve nada)."""
    if not os.path.exists(DB_PATH):
        return None
    if banco().um("SELECT value FROM settings WHERE key='migrado_sqlite'"):
        print("aviso: existe aluno.db mas a migracao ja foi feita; arquivo ignorado", flush=True)
        return None
    from produtos_core.migrar import migrar
    rel = migrar(DB_PATH, _url(), "public", SCHEMA, migracao=_colunas_novas)
    ruins = {t: v for t, v in rel.items() if v[0] != "ok"}
    if ruins:
        raise RuntimeError(f"migracao do aluno.db com contagem diferente: {ruins}")
    banco().exec("INSERT INTO settings(key,value) VALUES ('migrado_sqlite', ?)", (time.strftime("%Y-%m-%dT%H:%M:%S"),))
    os.replace(DB_PATH, DB_PATH + ".migrado-" + time.strftime("%Y%m%d-%H%M%S"))
    for extra in ("-wal", "-shm"):
        if os.path.exists(DB_PATH + extra):
            os.replace(DB_PATH + extra, DB_PATH + extra + ".migrado")
    return rel


def _colunas_novas(b):
    for table, col, ddl in MIGRATIONS:
        if col not in b._cols(table):
            b.exec(ddl)
    b.exec("CREATE INDEX IF NOT EXISTS ix_users_cpf ON users(cpf)")


def init():
    os.makedirs(DATA, exist_ok=True)
    for sub in ("src", "media", "assets", "recordings", "tmp", "photos"):
        os.makedirs(os.path.join(DATA, sub), exist_ok=True)
    _colunas_novas(banco())
    rel = _migrar_sqlite()
    if rel:
        print("migracao do aluno.db para o Postgres:", rel, flush=True)


def q(sql, args=()):
    return _rodar(lambda b: b.todos(sql, _args(args)))


def one(sql, args=()):
    r = q(sql, args)
    return r[0] if r else None


def x(sql, args=()):
    """Executa e devolve o id da linha inserida (quando a tabela tem id)."""
    return _rodar(lambda b: b.exec(sql, _args(args)).lastrowid)
