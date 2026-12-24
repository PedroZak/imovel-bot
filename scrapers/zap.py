"""
scrapers/zap.py
───────────────
Scraper para ZAP Imóveis e VivaReal (mesmo backend).

Os anúncios vêm do JSON-LD (<script type="application/ld+json">). O
Cloudflare barra o GitHub Actions; de IP residencial funciona.
"""

import json, re, time, logging, requests
from typing import Optional, Literal
from scrapers.base import Listing, salvar_debug
from utils.text    import extrair_area, extrair_numero, extrair_quartos, para_float, para_int

logger = logging.getLogger(__name__)
Portal = Literal["ZAP", "VIVA_REAL"]

SEARCH_URL = {
    "ZAP":       "https://www.zapimoveis.com.br/venda/apartamentos/sp+sao-paulo/",
    "VIVA_REAL": "https://www.vivareal.com.br/venda/sp/sao-paulo/apartamento_residencial/",
}
HEADERS = {
    "User-Agent":                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept":                    "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language":           "pt-BR,pt;q=0.9",
    "Upgrade-Insecure-Requests": "1",
}

# Palavras que indicam aluguel, não venda — descarta o anúncio.
# Mesma proteção que olx.py já tinha; ZAP também mistura "para locação"
# em buscas de venda (visto em teste manual: um "Apartamento para
# locação" apareceu no meio de resultados de venda).
_PALAVRAS_ALUGUEL = ("aluguel", "alugar", "para locação", "locacao", "rental", "lease")


# ── API pública ───────────────────────────────────────────────

def buscar(cfg: dict, portal: Portal = "ZAP") -> list[Listing]:
    session = _criar_sessao(portal)
    listings = []

    for pagina in range(1, 6):
        url = _montar_url(cfg, portal, pagina)
        try:
            resp = session.get(url, timeout=20)
            if resp.status_code == 403 or "cf-mitigated" in resp.headers:
                # ERROR: é o que o painel "Fontes" captura (main._CapturaErros).
                logger.error(
                    f"{portal} bloqueado pelo Cloudflare (HTTP {resp.status_code}) na p.{pagina}"
                )
                break
            resp.raise_for_status()
        except requests.RequestException as e:
            logger.error(f"{portal} erro p.{pagina}: {e}"); break

        if pagina == 1:
            salvar_debug(resp.text, portal.lower())

        novos = _parsear_jsonld(resp.text, portal)
        if not novos:
            break
        # Parte dos anúncios vem sem cidade; a busca já é de uma cidade só.
        for listing in novos:
            listing.cidade = listing.cidade or cfg["mercado"].get("cidade", "")

        listings.extend(novos)
        logger.info(f"{portal} p.{pagina}: {len(novos)} anúncios")
        time.sleep(2.5)

    return listings


def _criar_sessao(portal: Portal) -> requests.Session:
    """Visita a homepage primeiro para obter cookies de sessão."""
    session = requests.Session()
    session.headers.update(HEADERS)
    home = ("https://www.zapimoveis.com.br" if portal == "ZAP"
            else "https://www.vivareal.com.br")
    try:
        session.get(home, timeout=10)
        time.sleep(2.0)
    except requests.RequestException:
        pass
    return session


# ── Parsing ───────────────────────────────────────────────────

def _parsear_jsonld(html: str, portal: Portal) -> list[Listing]:
    """
    Extrai anúncios de blocos <script type="application/ld+json">.
    Suporta ItemList (itemListElement) e RealEstateListing diretos.
    """
    blocos = re.findall(
        r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html, re.DOTALL | re.IGNORECASE,
    )
    resultados: list[Listing] = []

    for bloco in blocos:
        try:
            obj = json.loads(bloco)
        except json.JSONDecodeError:
            continue

        if isinstance(obj, dict) and obj.get("@type") == "ItemList":
            for el in obj.get("itemListElement", []):
                item = el.get("item") if isinstance(el, dict) else None
                if item:
                    l = _jsonld_item_para_listing(item, portal)
                    if l: resultados.append(l)

        elif isinstance(obj, dict) and obj.get("@type") == "RealEstateListing":
            main = obj.get("mainEntity") or []
            if isinstance(main, dict):
                main = [main]
            for ent in main:
                l = _jsonld_item_para_listing(ent, portal)
                if l: resultados.append(l)

        elif isinstance(obj, list):
            for ent in obj:
                l = _jsonld_item_para_listing(ent, portal)
                if l: resultados.append(l)

    return resultados


# Padrão do título do ZAP: "...em <Bairro>, <Cidade>" no final.
# O JSON-LD do ZAP não tem um campo confiável de bairro — o schema.org
# PostalAddress.addressLocality retorna a CIDADE (não o bairro), o que
# fazia todo listing cair com bairro="São Paulo"/"Campinas" e ser
# reprovado por "bairro fora do radar" mesmo tendo dado bom. O título
# sempre traz o bairro real, então extrai de lá nesta camada.
_PADRAO_BAIRRO_CIDADE = re.compile(r".*\bem\s+([^,]+?),\s*(.+?)\s*$")


def _extrair_bairro_cidade_titulo(nome: str) -> tuple[str, str]:
    if not nome:
        return "", ""
    m = _PADRAO_BAIRRO_CIDADE.match(nome)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return "", ""


def _jsonld_item_para_listing(item: dict, portal: Portal) -> Optional[Listing]:
    try:
        if not isinstance(item, dict):
            return None
        nome    = item.get("name", "")
        url     = item.get("url", "")
        oferta  = item.get("offers", {}) if isinstance(item.get("offers"), dict) else {}
        preco   = extrair_numero(str(oferta.get("price", "")))
        end     = item.get("address", {}) if isinstance(item.get("address"), dict) else {}
        descricao = item.get("description", "")

        if not (nome or url):
            return None

        # Aluguel disfarçado na busca de venda.
        texto_check = f"{nome} {descricao}".lower()
        if any(p in texto_check for p in _PALAVRAS_ALUGUEL):
            return None

        bairro_titulo, cidade_titulo = _extrair_bairro_cidade_titulo(nome)

        # Campo estruturado primeiro: título de lançamento traz faixa
        # ("24 - 40 m²"). O texto do título é só reserva.
        floor_size = item.get("floorSize")
        area = para_float(floor_size.get("value")) if isinstance(floor_size, dict) else None
        if not area:
            area = extrair_area(nome)

        quartos = para_int(item.get("numberOfBedrooms"))
        if quartos is None:
            quartos = extrair_quartos(nome)

        banheiros = para_int(item.get("numberOfBathroomsTotal"))

        return Listing(
            id        = re.sub(r"\W+", "", url)[-20:] or nome[:20],
            titulo    = nome,
            preco     = preco,
            area      = area,
            quartos   = quartos,
            banheiros = banheiros,
            bairro    = bairro_titulo or end.get("addressLocality", ""),
            cidade    = cidade_titulo,
            url       = url,
            descricao = descricao,
            fonte     = portal.lower().replace("_", ""),
        )
    except Exception as e:
        logger.debug(f"{portal}: erro ao parsear item JSON-LD: {e}")
        return None


# ── Helpers ───────────────────────────────────────────────────

def _montar_url(cfg: dict, portal: Portal, pagina: int) -> str:
    mc   = cfg.get("mercado", {})
    slug = mc.get("slug_zap")
    base = (f"https://www.zapimoveis.com.br/venda/apartamentos/{slug}/"
            if slug and portal == "ZAP" else SEARCH_URL[portal])
    qs = f"?pagina={pagina}"
    if mc.get("preco_max"): qs += f"&precoMaximo={mc['preco_max']}"
    if mc.get("preco_min"): qs += f"&precoMinimo={mc['preco_min']}"
    return base + qs

