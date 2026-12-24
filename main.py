"""
Coleta anúncios, dá nota e gera data/dashboard.html.

  python main.py            → mercado (São Paulo, Campinas e Piracicaba)
  python main.py --tier 3   → leilão (Caixa e Resale)
"""

import argparse, logging, os, re, yaml

from scrapers  import caixa_leilao, olx, quintoandar, resale, zap
from scrapers.base import Listing, LeilaoListing
from scorers   import leilao as scorer_leilao, mercado as scorer_mercado
from notifier  import dashboard
from utils     import historico, memoria
from utils.bairro import mesma_cidade, normalizar

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("main")

REFERENCIAS_CALIBRADAS_PATH = "referencias_calibradas.yaml"


# ── Config ────────────────────────────────────────────────────

def carregar_config(path: str = "config.yaml") -> dict:
    with open(path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    return _mesclar_calibragem(cfg)


def _mesclar_calibragem(cfg: dict, path: str = REFERENCIAS_CALIBRADAS_PATH) -> dict:
    """
    Usa o compra_m2 de calibragem/calibrar.py no lugar do valor manual. O
    config.yaml nunca é editado por código.
    """
    if not os.path.exists(path):
        return cfg

    try:
        with open(path, "r", encoding="utf-8") as f:
            calibragem = yaml.safe_load(f) or {}
    except Exception as e:
        logger.warning(f"Falha ao ler {path}, ignorando calibragem: {e}")
        return cfg

    regions_calibradas = calibragem.get("regions", {})
    regions_cfg = cfg.get("mercado", {}).get("regions", {})
    aplicados = 0

    for regiao_key, bairros in regions_calibradas.items():
        alvo = regions_cfg.get(regiao_key, {}).get("bairros_referencia", {})
        for bairro, dados in bairros.items():
            if bairro in alvo and dados.get("compra_m2"):
                alvo[bairro]["compra_m2"] = dados["compra_m2"]
                aplicados += 1

    if aplicados:
        logger.info(f"Calibragem aplicada: {aplicados} referência(s) de compra_m2 atualizadas "
                     f"({calibragem.get('gerado_em', 'data desconhecida')})")
    return cfg


# ── Coleta com painel de saúde ────────────────────────────────

class _CapturaErros(logging.Handler):
    """Guarda as mensagens ERROR dos scrapers durante uma coleta."""
    def __init__(self):
        super().__init__(level=logging.ERROR)
        self.mensagens: list = []

    def emit(self, record):
        self.mensagens.append(record.getMessage())


def _resumir_erro(msg: str) -> str:
    """'OLX erro p.2: HTTP Error 403: ' -> 'bloqueada (HTTP 403) na pág. 2'."""
    cod = re.search(r"HTTP(?: Error)? (\d{3})", msg)
    pag = re.search(r"(?:p\.|página=)(\d+)", msg)
    if cod and cod.group(1) == "403":
        base = "bloqueada (HTTP 403)"
    elif "Cloudflare" in msg:  # desafio do Cloudflare sem 403 explícito
        base = "bloqueada (Cloudflare)"
    elif cod:
        base = f"erro HTTP {cod.group(1)}"
    else:
        base = "erro de coleta"
    return base + (f" na pág. {pag.group(1)}" if pag else "")


def _coletar_fonte(nome: str, fn, *args, **kwargs) -> tuple:
    """
    Roda um scraper e devolve (listings, erro). `erro` é um texto curto se o
    scraper registrou ERROR ou levantou exceção, senão None.

    Em falha HTTP os scrapers logam ERROR e devolvem a lista parcial; o
    retorno sozinho não revela bloqueio, por isso a captura do log.
    """
    captura = _CapturaErros()
    log_scrapers = logging.getLogger("scrapers")
    log_scrapers.addHandler(captura)
    novos, erro = [], None
    try:
        novos = fn(*args, **kwargs)
    except Exception as e:
        logger.error(f"{nome} falhou: {e}")
        erro = f"erro de coleta ({type(e).__name__})"
    finally:
        log_scrapers.removeHandler(captura)
    if erro is None and captura.mensagens:
        erro = _resumir_erro(captura.mensagens[0])
    return novos, erro


# ── Mercado (tier 1) ──────────────────────────────────────────

def rodar_tier1(cfg: dict):
    resultados: dict = {}
    saude: list = []
    for info in cfg["mercado"]["regions"].values():
        nome = info["display_name"]
        logger.info(f"--- {nome} ---")
        resultados[nome], saude_regiao = _coletar_e_pontuar(config_da_regiao(cfg, info), nome)
        saude.extend(saude_regiao)
    _publicar(resultados_mercado=resultados, saude_mercado=saude)


def config_da_regiao(cfg: dict, info: dict) -> dict:
    """O que a região define vale sobre os padrões de `mercado`."""
    return {
        **cfg,
        "mercado": {**cfg["mercado"], **info},
        "bairros_referencia": info["bairros_referencia"],
    }


def _publicar(**kwargs):
    """Falha no dashboard não pode derrubar a rodada."""
    try:
        logger.info(f"📊 Dashboard: {dashboard.salvar_e_abrir(**kwargs)}")
    except Exception as e:
        logger.warning(f"Falha ao gerar dashboard (não crítico): {e}")


def _coletar_e_pontuar(cfg: dict, regiao: str) -> tuple:
    """Devolve (aprovados, saude); `saude` alimenta o painel "Fontes"."""
    db   = cfg["db_path"]
    refs = cfg["bairros_referencia"]

    fontes = [
        ("OLX",         "olx",         olx.buscar,         {"cfg": cfg}),
        ("ZAP",         "zap",         zap.buscar,         {"cfg": cfg, "portal": "ZAP"}),
        ("QuintoAndar", "quintoandar", quintoandar.buscar, {"cfg": cfg}),
    ]
    if cfg["mercado"].get("vivareal"):
        fontes.append(("VivaReal", "vivareal", zap.buscar, {"cfg": cfg, "portal": "VIVA_REAL"}))

    listings, saude = [], []
    for nome, chave, fn, kwargs in fontes:
        novos, erro = _coletar_fonte(nome, fn, **kwargs)
        listings.extend(novos)
        logger.info(f"{nome} [{regiao}]: {len(novos)} anúncios coletados")
        saude.append({"escopo": regiao, "fonte": nome, "chave": chave,
                      "coletados": len(novos), "erro": erro, "recuperados": 0})

    # Antes do histórico: anúncio de outra cidade contaminaria a mediana.
    listings = [l for l in listings if mesma_cidade(l.cidade, cfg["mercado"]["cidade"])]

    # O histórico recebe todos, não só os aprovados (enviesaria a mediana pra
    # baixo), e só os desta rodada, por isso vem antes da memória.
    try:
        historico.registrar_listings(db, listings, refs, regiao=regiao)
    except Exception as e:
        logger.warning(f"Falha ao gravar histórico de preços (não crítico): {e}")

    listings = _somar_memoria(db, regiao, listings, Listing, saude, refs)
    listings = quintoandar.remover_indisponiveis(listings)

    aprovados = scorer_mercado.filtrar_e_ordenar(listings, cfg)
    logger.info(f"⭐ {len(aprovados)} imóveis [{regiao}]")
    return aprovados, saude


def _somar_memoria(db, escopo, listings, classe, saude, refs=None) -> list:
    """Acrescenta os anúncios vistos nos últimos dias que não vieram agora."""
    listings, recuperados = memoria.mesclar(db, escopo, listings, classe, refs=refs)
    for item in saude:
        item["recuperados"] = recuperados.get(item["chave"], 0)
    return listings


# ── Leilão (tier 3) ───────────────────────────────────────────

def rodar_tier3(cfg: dict):
    listings, saude = [], []
    for nome, chave, fn in (("Caixa",  "caixa_leilao", caixa_leilao.buscar),
                            ("Resale", "resale",       resale.buscar)):
        novos, erro = _coletar_fonte(nome, fn, cfg)
        listings.extend(novos)
        logger.info(f"{nome}: {len(novos)} leilões coletados")
        saude.append({"escopo": "Leilão", "fonte": nome, "chave": chave,
                      "coletados": len(novos), "erro": erro, "recuperados": 0})

    listings  = _somar_memoria(cfg["db_path"], "leilao", listings, LeilaoListing, saude)
    aprovados = scorer_leilao.filtrar_e_ordenar(listings, cfg)
    _publicar(
        resultados_leilao=_agrupar_leilao_por_cidade(aprovados, cfg["leilao"]["cidades"]),
        saude_leilao=saude,
    )


def _agrupar_leilao_por_cidade(aprovados: list, cidades_cfg: list) -> dict:
    """
    Agrupa aprovados de leilão por cidade, na ordem de leilao.cidades.
    Caixa devolve a cidade em caixa alta/sem acento ("SAO PAULO") e a
    Resale com acento — normaliza pra casar com o nome canônico do
    config; cidade fora da lista mantém o texto original.
    """
    canonico = {normalizar(c): c for c in cidades_cfg}
    grupos: dict = {}
    for r in aprovados:
        bruto = r.listing.cidade or "Cidade não informada"
        nome = canonico.get(normalizar(bruto), bruto)
        grupos.setdefault(nome, []).append(r)

    ordem = {c: i for i, c in enumerate(cidades_cfg)}
    return dict(sorted(grupos.items(), key=lambda kv: ordem.get(kv[0], len(ordem))))


# ── Entry point ───────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="imovel-bot")
    parser.add_argument("--tier", type=int, choices=[1, 3], default=1,
                        help="1 = mercado (padrão), 3 = leilão")
    args = parser.parse_args()

    cfg = carregar_config()
    historico.inicializar(cfg["db_path"])
    memoria.inicializar(cfg["db_path"])

    if args.tier == 1:
        rodar_tier1(cfg)
    else:
        rodar_tier3(cfg)


if __name__ == "__main__":
    main()
