"""Recipe Box — starter app for Week 8.

A tiny FastAPI service for recipes and tags, with a static frontend. Use it as the
playground for concurrent multi-agent work and a generator-critic loop.

Run:
    pip install -r requirements.txt
    uvicorn main:app --reload
    # open http://localhost:8000/
Test:
    pytest
"""
import json
import re
import sqlite3
from fractions import Fraction
from contextlib import closing
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

BASE = Path(__file__).parent
DB_PATH = BASE / "recipes.db"

app = FastAPI(title="Recipe Box")


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with closing(get_db()) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS recipes (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                title       TEXT NOT NULL,
                ingredients TEXT NOT NULL,  -- JSON list of strings
                tags        TEXT NOT NULL   -- JSON list of strings
            )"""
        )
        conn.commit()


init_db()


class RecipeIn(BaseModel):
    title: str
    ingredients: list[str] = []
    tags: list[str] = []


def _row_to_recipe(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "ingredients": json.loads(row["ingredients"]),
        "tags": json.loads(row["tags"]),
    }


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html")


@app.post("/recipes")
def create_recipe(recipe: RecipeIn):
    with closing(get_db()) as conn:
        cur = conn.execute(
            "INSERT INTO recipes (title, ingredients, tags) VALUES (?, ?, ?)",
            (recipe.title, json.dumps(recipe.ingredients), json.dumps(recipe.tags)),
        )
        conn.commit()
        rid = cur.lastrowid
    return {"id": rid, **recipe.model_dump()}


@app.get("/recipes")
def list_recipes(tag: str | None = Query(None, description="only recipes with this tag")):
    with closing(get_db()) as conn:
        rows = conn.execute("SELECT * FROM recipes ORDER BY id").fetchall()
    recipes = [_row_to_recipe(r) for r in rows]
    if tag is not None:
        wanted = tag.strip().lower()
        recipes = [r for r in recipes if wanted in (t.lower() for t in r["tags"])]
    return recipes


@app.get("/recipes/{recipe_id}")
def get_recipe(recipe_id: int):
    with closing(get_db()) as conn:
        row = conn.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="unknown recipe")
    return _row_to_recipe(row)


_QTY_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]+)?\s+(.+?)\s*$")


def _parse_ingredient(text: str) -> tuple[float | None, str, str]:
    """Split "200 g flour" into (200.0, "g", "flour"). Unparseable -> (None, "", text)."""
    m = _QTY_RE.match(text)
    if not m:
        return None, "", text.strip()
    qty, unit, name = m.groups()
    return float(qty), (unit or "").lower(), name.strip()


def _fmt_qty(qty: float) -> str:
    return str(int(qty)) if qty == int(qty) else f"{qty:g}"


@app.get("/shopping-list")
def shopping_list(ids: str = Query(..., description="comma-separated recipe ids")):
    try:
        recipe_ids = [int(i) for i in ids.split(",") if i.strip()]
    except ValueError:
        raise HTTPException(status_code=422, detail="ids must be integers")
    if not recipe_ids:
        raise HTTPException(status_code=422, detail="ids must not be empty")

    totals: dict[tuple[str, str], float] = {}   # (name, unit) -> summed quantity
    plain: dict[str, str] = {}                  # name (lowercase) -> original text
    order: list[tuple] = []
    with closing(get_db()) as conn:
        for rid in dict.fromkeys(recipe_ids):   # ignore repeated ids, keep order
            row = conn.execute("SELECT * FROM recipes WHERE id = ?", (rid,)).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail=f"unknown recipe {rid}")
            for text in json.loads(row["ingredients"]):
                qty, unit, name = _parse_ingredient(text)
                key = name.lower()
                if qty is None:
                    if key not in plain:
                        plain[key] = text.strip()
                        order.append(("plain", key))
                else:
                    k = (key, unit)
                    if k not in totals:
                        order.append(("qty", k))
                    totals[k] = totals.get(k, 0) + qty
    items = []
    for kind, k in order:
        if kind == "plain":
            items.append(plain[k])
        else:
            name, unit = k
            items.append(" ".join(x for x in (_fmt_qty(totals[k]), unit, name) if x))
    return {"recipe_ids": recipe_ids, "items": items}


_UNICODE_FRACTIONS = {"½": "1/2", "⅓": "1/3", "⅔": "2/3", "¼": "1/4", "¾": "3/4", "⅛": "1/8"}
# one number: "1 1/2", "1/2", "½", "1½", "2.5", "200"
_NUM = r"(?:\d+\s+\d+/\d+|\d+/\d+|\d+[½⅓⅔¼¾⅛]|[½⅓⅔¼¾⅛]|\d+(?:\.\d+)?)"
# a quantity is one number or a range of two ("2-3", "2 to 3"), then a word boundary
_QTY_PREFIX = re.compile(rf"^(\s*)({_NUM})(?:(\s*(?:-|–|to)\s*)({_NUM}))?(?=\s|[A-Za-z]|$)")


def _to_fraction(token: str) -> Fraction:
    for sym, ascii_ in _UNICODE_FRACTIONS.items():
        if sym in token:
            whole = token.replace(sym, "").strip()
            return Fraction(ascii_) + (Fraction(whole) if whole else 0)
    parts = token.split()
    if len(parts) == 2:  # mixed number "1 1/2"
        return Fraction(parts[0]) + Fraction(parts[1])
    return Fraction(token)


def _fmt_scaled(value: Fraction) -> str:
    return _fmt_qty(round(float(value), 2))


def _scale_ingredient(text: str, factor: float) -> str:
    """Scale the leading quantity of an ingredient line.

    Supports integers, decimals, fractions ("1/2"), mixed numbers ("1 1/2"), unicode
    fractions ("½") and ranges ("2-3"). If the leading quantity can't be parsed safely
    (no number, "1,5 kg", ...) the line is returned UNCHANGED: never a corrupted value.
    """
    m = _QTY_PREFIX.match(text)
    if not m:
        return text
    lead, first, sep, second = m.groups()
    f = Fraction(str(factor))
    out = lead + _fmt_scaled(_to_fraction(first) * f)
    if second:
        out += sep + _fmt_scaled(_to_fraction(second) * f)
    return out + text[m.end():]


@app.get("/recipes/{recipe_id}/scaled")
def scaled_recipe(recipe_id: int, factor: float = Query(..., gt=0)):
    recipe = get_recipe(recipe_id)  # raises 404 for unknown ids
    recipe["ingredients"] = [_scale_ingredient(t, factor) for t in recipe["ingredients"]]
    return recipe
