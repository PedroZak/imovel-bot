"""
scorers/mercado.py
──────────────────
Filtros eliminatórios e nota 0–100 dos imóveis de mercado.

Cada critério é proporcional: vale 0 no pior ponto da faixa e o peso cheio no
melhor, sem degraus. Região sem `trabalho` no config.yaml não tem critério de
distância, e a nota é a proporção dos pontos possíveis.
"""

import logging
from typing import Optional

from scorers       import flip
from scorers.base  import ScoreResult
from scrapers.base import Listing
from utils.agrupar import agrupar_similares
from utils.bairro  import mesma_cidade, resolver_bairro, texto_localizacao
from utils.geo     import distancia_km

logger = logging.getLogger(__name__)

PESOS = {
    "preco":      35,   # desconto sobre a referência do bairro: 0% → 45%
    "distancia":  20,   # do limite do raio até 1 km do trabalho
    "retorno":    15,   # aluguel menos custos, ao mês: 0,4% → 1,0% do preço
    "condominio": 15,   # do teto até R$ 400
    "area":       10,   # 40 → 80 m²
    "vaga":        5,
}


def _faixa(valor: float, pior: float, melhor: float) -> float:
    return min(max((valor - pior) / (melhor - pior), 0), 1)


def _motivo_reprovacao(l: Listing, mc: dict, bairro: Optional[str],
                       distancia: Optional[float]) -> Optional[str]:
    # Bairros se repetem entre cidades ("Jardim Paulista" existe também em São
    # José dos Campos).
    if not mesma_cidade(l.cidade, mc["cidade"]):
        return f"Outra cidade: {l.cidade or 'não informada'}"
    if not bairro:
        return f"Bairro fora da lista: {l.bairro or 'não informado'}"
    if not l.preco or not l.area:
        return "Sem preço ou sem área"
    if not mc["preco_min"] <= l.preco <= mc["preco_max"]:
        return "Preço fora da faixa"
    if l.area < mc["area_min"]:
        return "Área abaixo do mínimo"
    if l.quartos is not None and l.quartos < mc["quartos_min"]:
        return "Menos quartos que o mínimo"
    if l.condominio and l.condominio > mc["condominio_max"]:
        return "Condomínio acima do teto"
    if distancia is not None and distancia > mc["raio_max_km"]:
        return "Longe do trabalho"
    return None


def avaliar(listing: Listing, cfg: dict) -> ScoreResult:
    mc     = cfg["mercado"]
    refs   = cfg["bairros_referencia"]
    bairro = resolver_bairro(texto_localizacao(listing), refs)

    trabalho  = mc.get("trabalho")
    distancia = (
        distancia_km(listing.lat, listing.lng, trabalho["lat"], trabalho["lng"])
        if trabalho and listing.lat and listing.lng else None
    )

    motivo = _motivo_reprovacao(listing, mc, bairro, distancia)
    if motivo:
        return ScoreResult(listing=listing, motivo_reprovacao=motivo)

    ref      = refs[bairro]
    desconto = 1 - listing.preco_m2 / ref["compra_m2"]
    if desconto < mc["desconto_min_pct"]:
        return ScoreResult(listing=listing, motivo_reprovacao="Desconto abaixo do mínimo")
    # Desconto grande demais é cadastro errado (ex. real: 7.240 m² por R$ 476 mil).
    if desconto >= mc.get("desconto_max_pct", 1):
        return ScoreResult(listing=listing, motivo_reprovacao="Dado suspeito")

    # Sem condomínio informado: supõe metade do teto, pra não premiar a omissão.
    condominio = listing.condominio or mc["condominio_max"] / 2
    retorno    = _retorno_mensal(listing, ref["aluguel_m2"], condominio)

    notas = {
        "preco":      _faixa(desconto, 0, 0.45),
        "retorno":    _faixa(retorno, 0.004, 0.010),
        "condominio": _faixa(condominio, mc["condominio_max"], 400),
        "area":       _faixa(listing.area, 40, 80),
        "vaga":       1 if listing.vagas else 0,
    }
    if trabalho:
        notas["distancia"] = 0.5 if distancia is None else _faixa(distancia, mc["raio_max_km"], 1)

    breakdown = {k: round(PESOS[k] * notas[k], 1) for k in PESOS if k in notas}
    score     = round(100 * sum(breakdown.values()) / sum(PESOS[k] for k in breakdown))

    resultado = ScoreResult(
        listing=listing, score=score, breakdown=breakdown,
        passou=score >= mc["score_minimo"],
        desconto_pct=desconto, referencia_m2=ref["compra_m2"],
        distancia_km=distancia, retorno_mensal=retorno,
    )
    resultado.flip = flip.calcular(resultado, cfg)
    return resultado


def _retorno_mensal(l: Listing, aluguel_m2: float, condominio: float) -> float:
    # Apartamento pequeno aluga por mais R$/m² que um grande.
    fator   = 1.15 if l.area <= 45 else 1.00 if l.area <= 60 else 0.88
    aluguel = aluguel_m2 * l.area * fator
    return (aluguel - condominio - (l.iptu or 0) / 12) / l.preco


def filtrar_e_ordenar(listings: list[Listing], cfg: dict) -> list[ScoreResult]:
    aprovados = sorted(
        (r for r in (avaliar(l, cfg) for l in listings) if r.passou),
        key=lambda r: (r.score, r.desconto_pct), reverse=True,
    )
    agrupados = agrupar_similares(aprovados)
    logger.info(f"{len(listings)} avaliados → {len(aprovados)} aprovados → {len(agrupados)} cards")
    return agrupados
