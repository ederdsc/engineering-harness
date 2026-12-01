from html import escape


def render(titles: list[str]) -> str:
    items = "".join(f"<li>{escape(title)}</li>" for title in titles)
    return f"""<!doctype html>
<html lang="pt-BR">
<meta charset="utf-8">
<title>Notas</title>
<h1>Notas</h1>
<form action="/api/notes" method="post">
  <label>Título <input name="title" required></label>
  <button>Salvar nota</button>
</form>
<ul>{items}</ul>
</html>"""
