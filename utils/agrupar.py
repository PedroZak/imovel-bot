"""
utils/agrupar.py
────────────────
Junta num card só os anúncios parecidos do mesmo endereço: o mesmo imóvel em
várias imobiliárias, ou unidades iguais do mesmo prédio. Pelos dados não dá
pra separar os dois casos, então nada é descartado — os demais ficam em
`ScoreResult.similares` e o card lista preço e link de cada um.
"""

from scrapers.base import Listing
from utils.bairro import normalizar
from utils.geo import distancia_km

DISTANCIA_KM = 0.15   # a mesma rua pode ter vários quilômetros


def agrupar_similares(resultados: list) -> list:
    """Recebe ScoreResult em ordem de preferência; mantém essa ordem."""
    grupos: list[list] = []
    por_chave: dict = {}
    for r in resultados:
        candidatos = por_chave.setdefault(_chave(r.listing), [])
        grupo = next((g for g in candidatos if _parecidos(g[0].listing, r.listing)), None)
        if grupo is None:
            grupo = []
            candidatos.append(grupo)
            grupos.append(grupo)
        grupo.append(r)

    principais = []
    for grupo in grupos:
        # Anúncio visto nesta rodada representa melhor que um da memória.
        principal = next((r for r in grupo if not r.listing.visto_por_ultimo), grupo[0])
        principal.similares = sorted(
            (r.listing for r in grupo if r is not principal), key=lambda l: l.preco,
        )
        principais.append(principal)
    return principais


def _chave(l: Listing) -> tuple:
    return normalizar(l.bairro), l.quartos, round(l.area)


def _parecidos(a: Listing, b: Listing) -> bool:
    if a.endereco and b.endereco:
        if normalizar(a.endereco) != normalizar(b.endereco):
            return False
        if a.lat and a.lng and b.lat and b.lng:
            return distancia_km(a.lat, a.lng, b.lat, b.lng) <= DISTANCIA_KM
    # Sem endereço ou coordenada, só o preço praticamente igual sustenta.
    return abs(a.preco - b.preco) <= 0.01 * a.preco
