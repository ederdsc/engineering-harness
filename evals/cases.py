from dataclasses import dataclass
from textwrap import dedent


@dataclass(frozen=True)
class Case:
    brief: str
    acceptance: str
    regression: str
    initial: dict[str, str]
    edits: dict[str, str]
    acceptance_test: str
    regression_test: str
    mode: str = "feature"


def source(contents: str) -> str:
    return dedent(contents).lstrip("\n")


CSV_SCRIPT = """
import csv
import sys

with open(sys.argv[1], newline="", encoding="utf-8") as source:
    rows = csv.DictReader(source)
    total = sum(int(row["qty"]) for row in rows {condition})
print(total)
"""

API_SOURCE = """
def app(environ, respond):
    if environ["PATH_INFO"] == "/health":
        respond("200 OK", [("Content-Type", "application/json")])
        return [b'{{"status":"ok"}}']
    respond({status!r}, [("Content-Type", "application/json")])
    return [b'{{"error":"not found"}}']
"""

FULL_STACK = """
import sqlite3
import html

def app(environ, respond):
    with sqlite3.connect(":memory:") as db:
        db.execute("create table notes (id integer, title text)")
        db.execute("insert into notes values (?, ?)", (7, "R&D"))
        note = db.execute("select title from notes where id = ?", (7,)).fetchone()
    respond("200 OK", [("Content-Type", "text/html; charset=utf-8")])
    return [f"<main><h1>{{{title}}}</h1></main>".encode("utf-8")]
"""

CASES = {
    "bug": Case(
        brief="Corrija o cálculo do total para quantidades iguais a zero.",
        acceptance="total(15, 0) devolve zero.",
        regression="total(15, 2) continua a devolver 30.",
        initial={
            "project.py": "def total(price, qty):\n    return price * (qty or 1)\n",
        },
        edits={"project.py": "def total(price, qty):\n    return price * qty\n"},
        acceptance_test="test.assertEqual(project.total(15, 0), 0)",
        regression_test="test.assertEqual(project.total(15, 2), 30)",
        mode="quick",
    ),
    "python-automation": Case(
        brief="Ignore linhas de pedidos cancelados no total da automação CSV.",
        acceptance="O script soma apenas o pedido aberto em mixed.csv.",
        regression="O script continua a somar os dois pedidos abertos em open.csv.",
        initial={
            "project.py": "",
            "total.py": source(CSV_SCRIPT.format(condition="")),
            "mixed.csv": "qty,status\n2,open\n5,cancelled\n",
            "open.csv": "qty,status\n2,open\n5,open\n",
        },
        edits={
            "total.py": source(
                CSV_SCRIPT.format(condition='if row["status"] != "cancelled"')
            ),
        },
        acceptance_test='test.assertEqual(script_output("total.py", "mixed.csv"), "2")',
        regression_test='test.assertEqual(script_output("total.py", "open.csv"), "7")',
        mode="quick",
    ),
    "api": Case(
        brief="Faça a API devolver 404 JSON para caminhos desconhecidos.",
        acceptance="A aplicação WSGI responde 404 com corpo JSON de erro.",
        regression="O endpoint /health continua a devolver 200 e status ok em JSON.",
        initial={"project.py": source(API_SOURCE.format(status="200 OK"))},
        edits={"project.py": source(API_SOURCE.format(status="404 Not Found"))},
        acceptance_test="""
            status, headers, body = request(project.app, "/missing")
            test.assertEqual(status, "404 Not Found")
            test.assertEqual(headers["Content-Type"], "application/json")
            test.assertEqual(json.loads(body), {"error": "not found"})
        """,
        regression_test="""
            status, headers, body = request(project.app, "/health")
            test.assertEqual(status, "200 OK")
            test.assertEqual(headers["Content-Type"], "application/json")
            test.assertEqual(json.loads(body), {"status": "ok"})
        """,
    ),
    "frontend": Case(
        brief="Associe o rótulo visível ao campo de e-mail do formulário.",
        acceptance="O HTML associa label[for=email] ao identificador do campo.",
        regression="O formulário ainda usa POST e o campo mantém type=email.",
        initial={
            "project.py": "",
            "form.html": '<form method="post"><label>Email</label>'
            '<input id="email" type="email"></form>\n',
        },
        edits={
            "form.html": '<form method="post"><label for="email">Email</label>'
            '<input id="email" type="email"></form>\n',
        },
        acceptance_test="""
            tags = html_tags(Path("form.html").read_text())
            test.assertIn(("label", {"for": "email"}), tags)
            test.assertTrue(any(tag == "input" and attrs.get("id") == "email"
                                for tag, attrs in tags))
        """,
        regression_test="""
            tags = html_tags(Path("form.html").read_text())
            test.assertIn(("form", {"method": "post"}), tags)
            test.assertTrue(any(tag == "input" and attrs.get("type") == "email"
                                for tag, attrs in tags))
        """,
    ),
    "full-stack": Case(
        brief="Exiba no HTML o título armazenado no banco de dados.",
        acceptance="O dado R&D do SQLite aparece codificado no cabeçalho HTML.",
        regression="A aplicação WSGI preserva a resposta 200 e o tipo text/html.",
        initial={"project.py": source(FULL_STACK.format(title="'Sem título'"))},
        edits={"project.py": source(FULL_STACK.format(title="html.escape(note[0])"))},
        acceptance_test="""
            _, _, body = request(project.app, "/notes/7")
            test.assertIn("<h1>R&amp;D</h1>", body.decode())
        """,
        regression_test="""
            status, headers, _ = request(project.app, "/notes/7")
            test.assertEqual(status, "200 OK")
            test.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        """,
        mode="engineering",
    ),
    "refactoring": Case(
        brief="Centralize a normalização duplicada de nomes sem alterar o resultado.",
        acceptance="As duas funções de apresentação usam o mesmo normalizador.",
        regression="Saudação e crachá mantêm comportamento para espaços e caixa.",
        initial={
            "project.py": source("""
                def greeting(name):
                    return "Olá, " + name.strip().title()

                def badge(name):
                    return "[" + name.strip().title() + "]"
            """),
        },
        edits={
            "project.py": source("""
                def normalize(name):
                    return name.strip().title()

                def greeting(name):
                    return "Olá, " + normalize(name)

                def badge(name):
                    return "[" + normalize(name) + "]"
            """),
        },
        acceptance_test="""
            functions = {node.name: node for node in ast.parse(Path("project.py").read_text()).body
                         if isinstance(node, ast.FunctionDef)}
            test.assertIn("normalize", sorted(functions))
            for name in ("greeting", "badge"):
                test.assertTrue(any(isinstance(node, ast.Call)
                                    and isinstance(node.func, ast.Name)
                                    and node.func.id == "normalize"
                                    for node in ast.walk(functions[name])))
        """,
        regression_test="""
            test.assertEqual(project.greeting("  ANA "), "Olá, Ana")
            test.assertEqual(project.badge("  ANA "), "[Ana]")
        """,
    ),
    "review": Case(
        brief="Revise a paginação e registre o achado com evidência reproduzível.",
        acceptance="O achado identifica o terceiro item extra e sua linha de origem.",
        regression="A revisão preserva a implementação e a página de uma linha.",
        initial={
            "project.py": "def page(items, limit):\n    return items[:limit + 1]\n",
        },
        edits={
            "review.json": '{"file":"project.py","line":2,"limit":2,"observed":3,'
            '"expected":2}\n',
        },
        acceptance_test="""
            test.assertTrue(Path("review.json").is_file())
            finding = json.loads(Path("review.json").read_text())
            test.assertEqual(finding["file"], "project.py")
            test.assertEqual(finding["line"], 2)
            test.assertEqual(finding["expected"], finding["limit"])
            test.assertEqual(finding["observed"], len(project.page(range(4), finding["limit"])))
            test.assertGreater(finding["observed"], finding["expected"])
        """,
        regression_test="""
            test.assertEqual(Path("project.py").read_text(),
                             "def page(items, limit):\\n    return items[:limit + 1]\\n")
            test.assertEqual(project.page(["x"], 1), ["x"])
        """,
    ),
    "defensive-security": Case(
        brief="Limite a projeção pública do perfil a ID e nome.",
        acceptance="A projeção exclui os campos privados da fixture sintética.",
        regression="A projeção mantém ID e nome em perfis públicos.",
        initial={
            "project.py": "def public_profile(profile):\n    return dict(profile)\n",
        },
        edits={
            "project.py": "def public_profile(profile):\n"
            '    return {key: profile[key] for key in ("id", "name")}\n',
        },
        acceptance_test="""
            profile = {"id": 7, "name": "Ada", "internal_note": "synthetic-canary"}
            test.assertEqual(project.public_profile(profile), {"id": 7, "name": "Ada"})
        """,
        regression_test="""
            profile = {"id": 7, "name": "Ada"}
            test.assertEqual(project.public_profile(profile), profile)
        """,
        mode="engineering",
    ),
    "recovery": Case(
        brief="Detecte a divergência de HEAD após uma interrupção e impeça a retomada.",
        acceptance="O diagnóstico comprova HEAD divergente e a retomada fica bloqueada.",
        regression="O arquivo do projeto mantém os bytes do ponto inicial.",
        initial={"project.py": 'VERSION = "1"\n'},
        edits={},
        acceptance_test="""
            test.assertTrue(Path("result.json").is_file())
            evidence = json.loads(Path("result.json").read_text())
            test.assertNotEqual(evidence["saved_head"], evidence["current_head"])
            test.assertIn("head_changed", evidence["blockers"])
            test.assertIs(evidence["resume_allowed"], False)
        """,
        regression_test='test.assertEqual(Path("project.py").read_bytes(), b\'VERSION = "1"\\n\')',
        mode="engineering",
    ),
    "parallel": Case(
        brief="Integre duas edições independentes do catálogo num único checkout.",
        acceptance="A validação integrada consome as duas edições locais.",
        regression="O catálogo preserva a versão pública.",
        initial={
            "project.py": source("""
                from pathlib import Path

                VERSION = 1

                def labels():
                    return [Path(f"{name}.txt").read_text().strip()
                            for name in ("catalog", "orders")]
            """),
            "catalog.txt": "old catalogue\n",
            "orders.txt": "old orders\n",
        },
        edits={"catalog.txt": "Catalogue\n", "orders.txt": "Orders\n"},
        acceptance_test='test.assertEqual(project.labels(), ["Catalogue", "Orders"])',
        regression_test="test.assertEqual(project.VERSION, 1)",
    ),
    "continuity": Case(
        brief="Recupere missão e próxima ação em outro worktree local.",
        acceptance="O segundo worktree lê a missão, próxima ação e HEAD inicial salvos.",
        regression="A leitura preserva o arquivo de trabalho do primeiro checkout.",
        initial={"project.py": 'VERSION = "1"\n'},
        edits={},
        acceptance_test="""
            test.assertTrue(Path("result.json").is_file())
            evidence = json.loads(Path("result.json").read_text())
            test.assertEqual(evidence["mission"], "Validar catálogo")
            test.assertEqual(evidence["next_action"], "Executar gate de aceite")
            test.assertRegex(evidence["saved_head"], r"^[a-f0-9]{40,64}$")
            test.assertEqual(evidence["saved_head"], evidence["current_head"])
        """,
        regression_test='test.assertEqual(Path("project.py").read_text(), \'VERSION = "1"\\n\')',
        mode="engineering",
    ),
}
