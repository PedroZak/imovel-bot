"""Tipos devolvidos pelos scorers."""

from dataclasses import dataclass, field
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from scrapers.base import Listing, LeilaoListing


@dataclass
class ScoreResult:
    """Resultado do scorer de mercado."""
    listing:           "Listing"
    score:             float = 0
    breakdown:         dict  = field(default_factory=dict)
    passou:            bool  = False
    motivo_reprovacao: Optional[str] = None

    # Preenchidos só em quem passa dos filtros.
    desconto_pct:      Optional[float] = None   # abaixo da referência do bairro
    referencia_m2:     Optional[float] = None
    distancia_km:      Optional[float] = None   # até o trabalho, em linha reta
    retorno_mensal:    Optional[float] = None   # aluguel menos custos / preço

    # Análise de flip (compra + reforma + venda) — ver scorers/flip.py.
    # None quando não dá pra estimar com segurança (falta quartos,
    # banheiros ou referência de bairro).
    flip:               Optional["FlipResult"] = None

    # Outros anúncios parecidos do mesmo endereço — ver utils/agrupar.py.
    similares:          list = field(default_factory=list)


@dataclass
class FlipResult:
    """
    Compra, reforma e venda (scorers/flip.py). A venda usa a referência do
    bairro, sem prêmio pela reforma; a margem não desconta ITBI, corretagem
    nem imposto sobre o ganho.
    """
    quartos:                  int
    banheiros:                int
    custo_reforma_estimado:   float
    meses_reforma:            float
    meses_venda:              float
    custo_manutencao_estimado: float  # condomínio+IPTU × (meses_reforma + meses_venda)
    valor_venda_esperado:     float
    custo_total:              float   # compra + reforma + manutenção durante o período
    margem_estimada:          float   # valor_venda_esperado - custo_total
    margem_pct:               float
    veredito:                 str     # "bom_negocio" | "margem_apertada" | "nao_compensa"


@dataclass
class LeilaoScoreResult:
    """Resultado do scorer de leilão."""
    listing:            "LeilaoListing"
    score:              float
    breakdown:          dict
    justificativas:     list[str]
    passou:             bool
    alertas:            list[str]      = field(default_factory=list)
    motivo_reprovacao:  Optional[str]  = None
