"""
scrapers/quintoandar.py
─────────────────────────
Scraper para QuintoAndar via API interna (house-listing-search).

Achada por engenharia reversa: QuintoAndar é um SPA React (Next.js)
que não embute nenhum anúncio no HTML inicial — tudo carrega depois,
via chamada de API do navegador (mesmo motivo do OLX antes do fix de
RSC, mas aqui não tem __NEXT_DATA__/RSC nenhum pra aproveitar, é 100%
client-side). Usuário capturou um HAR real do navegador (15-16/09/2026)
e a chamada que traz os dados completos é:

    POST https://apigw.prod.quintoandar.com.br/house-listing-search/v3/search/list

Sem autenticação, sem cookie, sem chave de API — só precisa de headers
de navegador comuns (origin/referer/user-agent). Testado ao vivo direto
via curl_cffi antes de escrever este arquivo, nas 3 regiões do bot.

Lançamentos (empreendimentos ainda em construção) aparecem misturados
com anúncios normais quando a busca cobre a cidade inteira — preço/
área/quartos desses vêm como faixa do EMPREENDIMENTO inteiro (campo
`isPrimaryMarket`), não de uma unidade real específica. Descartados
aqui, mesma filosofia dos filtros hard do scorer: não avalia dado que
não é confiável.
"""

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

import requests

from scrapers.base import Listing
from utils.bairro import normalizar

logger = logging.getLogger(__name__)

API_URL = "https://apigw.prod.quintoandar.com.br/house-listing-search/v3/search/list"
SITE = "https://www.quintoandar.com.br"
PAGE_SIZE = 50         # com 100 a API devolve uma lista diferente
MAX_RESULTADOS = 1000  # a API recusa (HTTP 400) paginação além disso
MAX_DIVISOES = 3
PAUSA = 0.7            # segundos entre requisições

HEADERS = {
    "accept": "application/json",
    "content-type": "application/json",
    "origin": "https://www.quintoandar.com.br",
    "referer": "https://www.quintoandar.com.br/",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
}

FIELDS = [
    "id", "salePrice", "area", "bedrooms", "bathrooms", "parkingSpaces",
    "iptuPlusCondominium", "address", "regionName", "neighbourhood", "city",
    "imageList", "type", "forSale", "isPrimaryMarket", "location",
]


# ── API pública ───────────────────────────────────────────────

def buscar(cfg: dict) -> list[Listing]:
    """
    Busca a região configurada em cfg['mercado']['quintoandar'] (ver
    config.yaml). Região sem slug/coordenada é pulada (log debug).

    `areas`: caixas só em volta dos bairros-alvo — o bairro é filtrado ANTES
    da leitura. Sem isso (lendo o começo da cidade inteira) o bot via 120 de
    ~80 mil anúncios de SP. O campo `neighborhoods` da API é ignorado por ela
    (testado em 24/12/2026), por isso o recorte é geográfico; sobra de bairro
    vizinho dentro da caixa cai no filtro de bairro do scorer. Sem `areas`,
    usa o `viewport` da cidade.

    `cidade` (opcional): descarta anúncio de outra cidade. Necessário em
    Piracicaba, onde a API só responde a uma área larga que inclui Americana.
    """
    qa = cfg.get("mercado", {}).get("quintoandar")
    if not qa or not qa.get("slug") or not qa.get("coordenada"):
        logger.debug("QuintoAndar: região sem slug/coordenada configurados, pulando")
        return []

    areas = list((qa.get("areas") or {}).values()) or [qa.get("viewport")]
    so_cidade = normalizar(qa.get("cidade") or "")
    encontrados: dict[str, Listing] = {}   # por id: as caixas se sobrepõem
    for area in filter(None, areas):
        for listing in _buscar_area(cfg, qa, area):
            if so_cidade and normalizar(listing.cidade) != so_cidade:
                continue
            encontrados[listing.id] = listing
    return list(encontrados.values())


def remover_indisponiveis(listings: list[Listing]) -> list[Listing]:
    """
    Tira os anúncios vindos da memória (utils/memoria.py) que já saíram do ar.
    Os desta rodada a API acabou de devolver, então não são conferidos.
    """
    lembrados = [l for l in listings if l.fonte == "quintoandar" and l.visto_por_ultimo]
    with ThreadPoolExecutor(3) as pool:
        fora = {l.id for l, saiu in zip(lembrados, pool.map(_saiu_do_ar, lembrados)) if saiu}
    if fora:
        logger.info(f"QuintoAndar: {len(fora)} anúncio(s) da memória já saíram do ar")
    return [l for l in listings if not (l.fonte == "quintoandar" and l.id in fora)]


def _saiu_do_ar(listing: Listing) -> bool:
    """Na dúvida (rede, bloqueio) mantém o anúncio."""
    try:
        resp = requests.get(
            listing.url, headers={"user-agent": HEADERS["user-agent"]}, timeout=20,
        )
    except requests.RequestException:
        return False
    return "/indisponivel/" in resp.url


def _buscar_area(cfg: dict, qa: dict, viewport: dict, nivel: int = 0) -> list[Listing]:
    """Lê todas as páginas de uma caixa; se passar do teto da API, divide em 2."""
    listings: list[Listing] = []
    offset = 0

    while offset + PAGE_SIZE <= MAX_RESULTADOS:
        pagina = offset // PAGE_SIZE + 1
        try:
            resp = requests.post(
                API_URL, json=_montar_corpo(cfg, qa, offset, viewport),
                headers=HEADERS, timeout=20,
            )
            resp.raise_for_status()
            hits = resp.json().get("hits", {})
        except (requests.RequestException, ValueError) as e:
            logger.error(f"QuintoAndar erro p.{pagina}: {e}")
            break

        total = hits.get("total", {}).get("value", 0)
        if offset == 0 and total > MAX_RESULTADOS and nivel < MAX_DIVISOES:
            time.sleep(PAUSA)
            return [
                l for metade in _dividir(viewport)
                for l in _buscar_area(cfg, qa, metade, nivel + 1)
            ]

        itens = hits.get("hits", [])
        listings.extend(l for l in (_item_para_listing(h) for h in itens) if l)

        offset += PAGE_SIZE
        if not itens or offset >= total:
            break
        time.sleep(PAUSA)

    logger.info(f"QuintoAndar: {len(listings)} anúncios lidos na área")
    time.sleep(PAUSA)
    return listings


def _dividir(v: dict) -> list[dict]:
    """Corta a caixa ao meio pelo lado maior."""
    if v["north"] - v["south"] >= v["east"] - v["west"]:
        meio = (v["north"] + v["south"]) / 2
        return [{**v, "south": meio}, {**v, "north": meio}]
    meio = (v["east"] + v["west"]) / 2
    return [{**v, "west": meio}, {**v, "east": meio}]


# ── Montagem da requisição ──────────────────────────────────────

def _montar_corpo(cfg: dict, qa: dict, offset: int, viewport: dict) -> dict:
    mc = cfg.get("mercado", {})
    return {
        "slug": qa["slug"],
        "topics": [],
        "fields": FIELDS,
        "sorting": {"criteria": "RELEVANCE", "order": "DESC"},
        "pagination": {"pageSize": PAGE_SIZE, "offset": offset},
        "context": {"listShowing": True, "mapShowing": True, "numPhotos": 3, "isSSR": False},
        "filters": {
            "enableFlexibleSearch": True,
            "businessContext": "SALE",
            "location": {
                "coordinate": qa["coordenada"],
                "viewport": viewport,
                "neighborhoods": [],
                "countryCode": "BR",
            },
            "priceRange": [{
                "costType": "SALE_PRICE",
                "range": {
                    "min": mc.get("preco_min") or 50000,
                    "max": mc["preco_max"],
                },
            }],
            "availability": "ANY",
            "occupancy": "ANY",
            "houseSpecs": {
                "area": {"range": _minimo(mc.get("area_min"))},
                "houseTypes": ["Apartamento"],
                "amenities": [], "installations": [],
                "bathrooms": {"range": {}},
                "bedrooms": {"range": _minimo(mc.get("quartos_min"))},
                "parkingSpace": {"range": {}},
                "suites": {"range": {}},
            },
            "origin": "HYBRID",
        },
        "locationDescriptions": [{"description": qa["slug"]}],
    }


def _minimo(valor) -> dict:
    return {"min": valor} if valor else {}


# ── Parsing ──────────────────────────────────────────────────

def _item_para_listing(hit: dict) -> Optional[Listing]:
    try:
        s = hit.get("_source", {})

        # Lançamento — preço/área/quartos são faixa do empreendimento
        # inteiro, não de uma unidade real. Ver docstring do módulo.
        if s.get("isPrimaryMarket"):
            return None

        # businessContext=SALE já filtra no servidor, mas alguns itens
        # vêm com forSale=False mesmo assim (ex: só aluguel com opção
        # de compra futura) — checagem defensiva.
        if s.get("forSale") is False:
            return None

        preco = s.get("salePrice")
        area = s.get("area")
        if not preco or not area:
            return None

        list_id = str(s.get("id") or hit.get("_id") or "")
        if not list_id:
            return None

        # Anúncio de imobiliária parceira tem página própria; em /imovel/ ele
        # abre como "Imóvel indisponível". O caminho das fotos também difere.
        classificado = hit.get("origin") == "CLASSIFIED"
        secao = "classificado" if classificado else "imovel"
        pasta_foto = "v2/med" if classificado else "fit-in/600x450"

        tipo = s.get("type") or "Apartamento"
        bairro = s.get("neighbourhood") or s.get("regionName") or ""
        cidade = s.get("city") or ""

        # iptuPlusCondominium vem somado, sem separar — jogado inteiro
        # em condominio. O scorer soma condomínio + iptu/12 de qualquer
        # forma pro carry mensal (scorers/mercado.py:_calcular_metricas),
        # então o total da conta bate igual; só o breakdown individual
        # "condomínio vs IPTU" não fica exato pra essa fonte.
        condominio = s.get("iptuPlusCondominium")

        local = s.get("location") or {}

        fotos = [
            f"{SITE}/img/{pasta_foto}/{img}"
            for img in (s.get("imageList") or [])[:3]
        ]

        return Listing(
            id=list_id,
            titulo=f"{tipo} à venda em {bairro or cidade}",
            preco=float(preco),
            area=float(area),
            quartos=s.get("bedrooms"),
            banheiros=s.get("bathrooms"),
            vagas=s.get("parkingSpaces") or 0,
            bairro=bairro,
            cidade=cidade,
            url=f"{SITE}/{secao}/{list_id}/comprar",
            condominio=condominio,
            endereco=s.get("address"),
            lat=local.get("lat"),
            lng=local.get("lon"),
            fotos=fotos,
            fonte="quintoandar",
        )
    except Exception as e:
        logger.debug(f"QuintoAndar: erro ao parsear item: {e}")
        return None
