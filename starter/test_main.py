from fastapi.testclient import TestClient

from main import app

client = TestClient(app)


def test_create_and_get_recipe():
    r = client.post(
        "/recipes",
        json={"title": "Pancakes", "ingredients": ["flour", "milk"], "tags": ["breakfast"]},
    )
    assert r.status_code == 200
    rid = r.json()["id"]
    r2 = client.get(f"/recipes/{rid}")
    assert r2.status_code == 200
    assert r2.json()["title"] == "Pancakes"
    assert r2.json()["tags"] == ["breakfast"]


def test_list_recipes():
    client.post("/recipes", json={"title": "Toast"})
    r = client.get("/recipes")
    assert r.status_code == 200
    assert any(rec["title"] == "Toast" for rec in r.json())


def test_unknown_recipe_404():
    r = client.get("/recipes/99999")
    assert r.status_code == 404


def test_shopping_list_merges_and_dedupes():
    a = client.post("/recipes", json={"title": "A", "ingredients": ["200 g flour", "2 eggs", "salt"]}).json()["id"]
    b = client.post("/recipes", json={"title": "B", "ingredients": ["100 g Flour", "Salt", "1 cup milk"]}).json()["id"]
    r = client.get(f"/shopping-list?ids={a},{b}")
    assert r.status_code == 200
    items = r.json()["items"]
    assert "300 g flour" in items
    assert "2 eggs" in items
    assert "1 cup milk" in items
    assert len([i for i in items if i.lower() == "salt"]) == 1


def test_shopping_list_unknown_recipe_404():
    assert client.get("/shopping-list?ids=99999").status_code == 404


def test_shopping_list_bad_ids_422():
    assert client.get("/shopping-list?ids=abc").status_code == 422

def test_filter_by_tag():
    client.post("/recipes", json={"title": "Omelette", "tags": ["Breakfast", "eggs"]})
    client.post("/recipes", json={"title": "Steak", "tags": ["dinner"]})
    r = client.get("/recipes?tag=breakfast")
    assert r.status_code == 200
    titles = [x["title"] for x in r.json()]
    assert "Omelette" in titles
    assert "Steak" not in titles
    assert all("breakfast" in [t.lower() for t in x["tags"]] for x in r.json())


def test_filter_by_unknown_tag_returns_empty():
    assert client.get("/recipes?tag=nonexistent-tag").json() == []


def test_scaled_recipe():
    rid = client.post("/recipes", json={"title": "Bread", "ingredients": ["200 g flour", "salt", "2 eggs"]}).json()["id"]
    r = client.get(f"/recipes/{rid}/scaled?factor=2")
    assert r.status_code == 200
    assert r.json()["ingredients"] == ["400 g flour", "salt", "4 eggs"]


def test_scaled_fractional_factor():
    rid = client.post("/recipes", json={"title": "Half", "ingredients": ["150 g sugar"]}).json()["id"]
    assert client.get(f"/recipes/{rid}/scaled?factor=0.5").json()["ingredients"] == ["75 g sugar"]


def test_scaled_rejects_bad_factor():
    rid = client.post("/recipes", json={"title": "X", "ingredients": ["1 g y"]}).json()["id"]
    assert client.get(f"/recipes/{rid}/scaled?factor=0").status_code == 422
    assert client.get(f"/recipes/{rid}/scaled?factor=-2").status_code == 422


def test_scaled_unknown_recipe_404():
    assert client.get("/recipes/99999/scaled?factor=2").status_code == 404


import pytest
from main import _scale_ingredient


@pytest.mark.parametrize(
    "text, factor, expected",
    [
        ("200 g flour", 2, "400 g flour"),
        ("200g flour", 2, "400g flour"),
        ("1/2 cup milk", 2, "1 cup milk"),
        ("1/2 cup milk", 1.5, "0.75 cup milk"),
        ("1 1/2 cups flour", 2, "3 cups flour"),
        ("½ tsp salt", 2, "1 tsp salt"),
        ("2-3 cloves garlic", 2, "4-6 cloves garlic"),
        ("2.5 tbsp oil", 2, "5 tbsp oil"),
        ("salt", 3, "salt"),
        ("Juice of 2 lemons", 2, "Juice of 2 lemons"),
        ("1,5 kg potatoes", 2, "1,5 kg potatoes"),  # ambiguous decimal comma -> untouched
    ],
)
def test_scale_ingredient_formats(text, factor, expected):
    assert _scale_ingredient(text, factor) == expected
