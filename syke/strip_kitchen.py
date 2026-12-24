"""Names and pawn values for the ingredients (ing_*) and dishes (dish_*) some players still have in their bag.

THE STRIP game used to cook and sell these through SYKE. SYKE no longer talks to the game, so only the catalogue
is left: the bag can still name these items and the pawn shop can still price them, until the economy starts fresh.
"""
from __future__ import annotations

INGREDIENTS = {
    "bun": ("Burger buns", "🍞", 15),
    "patty": ("Beef patty", "🥩", 40),
    "cheese": ("Cheese", "🧀", 20),
    "lettuce": ("Lettuce", "🥬", 10),
    "tomato": ("Tomato", "🍅", 10),
    "onion": ("Onion", "🧅", 8),
    "bacon": ("Bacon", "🥓", 35),
    "egg": ("Eggs", "🥚", 12),
    "bread": ("Bread", "🍞", 15),
    "ham": ("Ham", "🍖", 30),
    "dough": ("Pizza dough", "🫓", 25),
    "sauce": ("Tomato sauce", "🥫", 15),
    "pepperoni": ("Pepperoni", "🍕", 30),
    "mushroom": ("Mushrooms", "🍄", 15),
    "pasta": ("Spaghetti", "🍝", 20),
    "cream": ("Cream", "🥛", 20),
    "garlic": ("Garlic", "🧄", 8),
    "chicken": ("Chicken", "🍗", 45),
    "flour": ("Flour", "🌾", 12),
    "sugar": ("Sugar", "🍬", 8),
    "butter": ("Butter", "🧈", 15),
    "milk": ("Milk", "🥛", 12),
    "berries": ("Berries", "🫐", 25),
    "chocolate": ("Chocolate", "🍫", 30),
    "coffee": ("Coffee beans", "☕", 20),
    "lemon": ("Lemons", "🍋", 10),
    "ice": ("Ice", "🧊", 5),
    "mint": ("Mint", "🌿", 10),
    "banana": ("Bananas", "🍌", 12),
    "potato": ("Potatoes", "🥔", 10),
    "avocado": ("Avocado", "🥑", 30),
}
DISHES = {
    "burger": ("Classic burger", "🍔", 140),
    "baconburger": ("Bacon double", "🍔", 220),
    "mushburger": ("Mushroom melt", "🍔", 150),
    "margherita": ("Margherita", "🍕", 160),
    "pepperoni": ("Pepperoni pizza", "🍕", 200),
    "funghi": ("Funghi", "🍕", 190),
    "marinara": ("Spaghetti marinara", "🍝", 130),
    "carbonara": ("Carbonara", "🍝", 190),
    "alfredo": ("Chicken alfredo", "🍝", 210),
    "garden": ("Garden salad", "🥗", 90),
    "caesar": ("Caesar salad", "🥗", 160),
    "avosalad": ("Avocado bowl", "🥗", 170),
    "grilledcheese": ("Grilled cheese", "🥪", 80),
    "club": ("Club sandwich", "🥪", 160),
    "blt": ("BLT", "🥪", 130),
    "pancakes": ("Pancake stack", "🍳", 120),
    "baconeggs": ("Bacon and eggs", "🍳", 140),
    "hashbrowns": ("Hash browns", "🍳", 90),
    "choccake": ("Chocolate cake", "🍰", 180),
    "berrypie": ("Berry pie", "🍰", 170),
    "sundae": ("Ice cream sundae", "🍰", 150),
    "lemonade": ("Lemonade", "🥤", 60),
    "milkshake": ("Chocolate milkshake", "🥤", 90),
    "icedcoffee": ("Iced coffee", "🥤", 70),
    "mocktail": ("Strip mojito (no rum)", "🥤", 80),
    "bananabread": ("Banana bread", "🍰", 140),
}

def is_food(key: str) -> bool:
    key = str(key)
    return (key.startswith("ing_") and key[4:] in INGREDIENTS) or (key.startswith("dish_") and key[5:] in DISHES)


def label(key: str) -> str:
    key = str(key)
    if key.startswith("ing_") and key[4:] in INGREDIENTS:
        n, e, _ = INGREDIENTS[key[4:]]
        return f"{e} {n}"
    if key.startswith("dish_") and key[5:] in DISHES:
        n, e, _ = DISHES[key[5:]]
        return f"{e} {n}"
    return key


def value(key: str) -> int:
    """What a food item is worth to a pawn shop: half price for groceries, nothing for cooked food (a perfect
    cook makes two portions, so paying for dishes would turn groceries into free money)."""
    key = str(key)
    if key.startswith("ing_") and key[4:] in INGREDIENTS:
        return INGREDIENTS[key[4:]][2] // 2
    return 0
