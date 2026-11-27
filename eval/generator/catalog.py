"""Reference data for synthetic invoices: supplier categories and their typical items."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from core.qr.schema import RateType

ItemRate = RateType | Literal["exempt"]


@dataclass(frozen=True)
class Item:
    description: str
    unit: str
    price_range: tuple[float, float]
    rate: ItemRate
    fractional: bool = False  # quantity can have decimals (kg, L, h)


@dataclass(frozen=True)
class Category:
    name: str
    trade_suffixes: tuple[str, ...]
    items: tuple[Item, ...]
    max_lines: int


CATEGORIES: tuple[Category, ...] = (
    Category(
        "supermercado",
        ("Supermercados", "Mercearia", "Hipermercado"),
        (
            Item("Leite meio-gordo 1L", "un", (0.65, 1.10), "reduced"),
            Item("Pão de mistura", "kg", (1.80, 3.50), "reduced", fractional=True),
            Item("Arroz carolino 1kg", "un", (1.10, 1.90), "reduced"),
            Item("Azeite virgem extra 750ml", "un", (5.50, 9.90), "reduced"),
            Item("Bacalhau graúdo", "kg", (9.90, 16.50), "reduced", fractional=True),
            Item("Fruta da época", "kg", (1.20, 3.90), "reduced", fractional=True),
            Item("Vinho tinto Douro 75cl", "un", (3.50, 12.00), "intermediate"),
            Item("Água mineral 6x1,5L", "un", (1.80, 3.20), "reduced"),
            Item("Detergente roupa 3L", "un", (6.90, 13.90), "normal"),
            Item("Papel higiénico 12 rolos", "un", (3.90, 7.50), "normal"),
        ),
        12,
    ),
    Category(
        "restauracao",
        ("Restaurante", "Snack-Bar", "Café"),
        (
            Item("Prato do dia", "un", (8.50, 14.00), "intermediate"),
            Item("Menu executivo", "un", (10.00, 18.00), "intermediate"),
            Item("Café expresso", "un", (0.70, 1.20), "intermediate"),
            Item("Sobremesa da casa", "un", (3.00, 5.50), "intermediate"),
            Item("Refrigerante 33cl", "un", (1.50, 2.80), "normal"),
            Item("Água 50cl", "un", (1.00, 1.80), "intermediate"),
        ),
        6,
    ),
    Category(
        "material_escritorio",
        ("Papelaria", "Office", "Material de Escritório"),
        (
            Item("Resma papel A4 80g", "un", (3.90, 6.50), "normal"),
            Item("Caneta esferográfica azul (cx 50)", "un", (8.00, 15.00), "normal"),
            Item("Toner impressora laser", "un", (39.00, 120.00), "normal"),
            Item("Dossier de arquivo lombada larga", "un", (2.10, 4.20), "normal"),
            Item("Agrafador metálico", "un", (6.50, 18.00), "normal"),
            Item("Bloco de notas A5", "un", (1.20, 3.50), "normal"),
            Item("Livro técnico", "un", (18.00, 45.00), "reduced"),
        ),
        8,
    ),
    Category(
        "servicos_ti",
        ("Informática", "Tecnologias", "Sistemas"),
        (
            Item("Consultoria técnica", "h", (35.00, 85.00), "normal", fractional=True),
            Item("Licença software anual", "un", (120.00, 1500.00), "normal"),
            Item("Alojamento web (mensal)", "un", (9.90, 49.00), "normal"),
            Item("Manutenção de equipamentos", "h", (30.00, 60.00), "normal", fractional=True),
            Item('Portátil 14"', "un", (650.00, 1450.00), "normal"),
            Item('Monitor 27"', "un", (180.00, 420.00), "normal"),
        ),
        5,
    ),
    Category(
        "combustivel",
        ("Combustíveis", "Postos de Abastecimento"),
        (
            Item("Gasóleo simples", "L", (1.55, 1.85), "normal", fractional=True),
            Item("Gasolina 95", "L", (1.70, 1.99), "normal", fractional=True),
            Item("Lavagem automática", "un", (6.00, 12.00), "normal"),
        ),
        2,
    ),
    Category(
        "saude_formacao",
        ("Clínica", "Centro de Formação", "Consultório"),
        (
            Item("Consulta de medicina no trabalho", "un", (25.00, 60.00), "exempt"),
            Item("Formação profissional certificada", "h", (20.00, 45.00), "exempt", True),
            Item("Exames complementares", "un", (15.00, 80.00), "exempt"),
            Item("Material didático", "un", (5.00, 25.00), "normal"),
        ),
        4,
    ),
)

PAYMENT_TERMS = (
    "Pronto pagamento",
    "Pagamento a 15 dias",
    "Pagamento a 30 dias",
    "Transferência bancária a 30 dias",
    "Pagamento a 60 dias",
)

EXEMPTION_REASON = "Isento ao abrigo do artigo 9.º do CIVA"
