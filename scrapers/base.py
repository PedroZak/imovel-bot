"""Tipos e utilitários compartilhados pelos scrapers."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


def salvar_debug(texto: str, fonte: str):
    """Guarda a última página lida em data/ (fora do git), pra quando um site mudar."""
    Path("data").mkdir(exist_ok=True)
    Path(f"data/debug_{fonte}.html").write_text(texto, encoding="utf-8")


@dataclass
class Listing:
    """Imóvel de mercado (OLX, ZAP, VivaReal, QuintoAndar)."""
    # Obrigatórios
    id:     str
    titulo: str
    bairro: str
    cidade: str
    url:    str
    fonte:  str

    # Preço e área
    preco:     Optional[float] = None
    area:      Optional[float] = None
    quartos:   Optional[int]   = None
    banheiros: Optional[int]   = None
    vagas:     int              = 0

    # Custos de carregamento
    condominio: Optional[float] = None
    iptu:       Optional[float] = None   # valor anual

    # Localização geográfica (para walkability)
    lat:      Optional[float] = None
    lng:      Optional[float] = None
    endereco: Optional[str]   = None

    # Extras
    descricao:      str            = ""
    fotos:          list           = field(default_factory=list)

    # Preenchido só pra anúncio recuperado da memória (utils/memoria.py):
    # ISO UTC da última vez que um scraper realmente o viu. None = visto
    # nesta rodada. Nunca é gravado de volta na memória.
    visto_por_ultimo: Optional[str] = None

    # Computado
    preco_m2: Optional[float] = field(init=False, default=None)

    def __post_init__(self):
        if self.preco and self.area and self.area > 0:
            self.preco_m2 = round(self.preco / self.area, 2)


@dataclass
class LeilaoListing:
    """Imóvel em leilão (Caixa Econômica Federal, Resale, ...)."""
    # Obrigatórios
    id:         str
    preco:      float    # lance mínimo
    avaliacao:  float    # avaliação da Caixa
    modalidade: str      # "1º Leilão" | "2º Leilão" | "Licitação Aberta"
    situacao:   str      # "Ocupado" | "Desocupado"
    estado:     str
    url_edital: str

    # Localização
    endereco: str = ""
    bairro:   str = ""
    cidade:   str = ""

    # Imóvel
    titulo:   str            = ""
    area:     Optional[float] = None
    quartos:  Optional[int]   = None
    foto:     Optional[str]   = None

    # Financeiro
    possui_dividas:       Optional[bool]  = None  # débitos de IPTU/condomínio não quantificados (ex: Resale)
    possui_contencioso:   Optional[bool]  = None  # ação judicial em andamento sobre o imóvel (ex: Resale)

    # Meta
    fonte: str = "caixa_leilao"

    # Mesmo significado de Listing.visto_por_ultimo (ver utils/memoria.py).
    visto_por_ultimo: Optional[str] = None

    # Computado
    desconto_pct: float = field(init=False, default=0.0)

    def __post_init__(self):
        if self.avaliacao > 0:
            self.desconto_pct = round(
                (self.avaliacao - self.preco) / self.avaliacao * 100, 1
            )
