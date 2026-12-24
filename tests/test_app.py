"""Regras que já quebraram uma vez. Nenhum teste acessa a rede."""

import json
from unittest.mock import MagicMock, patch

import pytest
import requests

import main
from notifier import dashboard
from scorers import leilao, mercado
from scrapers import caixa_leilao, olx, quintoandar, zap
from scrapers.base import LeilaoListing, Listing
from utils import historico, memoria
from utils.agrupar import agrupar_similares
from utils.bairro import resolver_bairro
from utils.geo import distancia_km
from utils.text import extrair_area, sanitizar_placeholder

CFG = main.carregar_config()
SP  = main.config_da_regiao(CFG, CFG["mercado"]["regions"]["sp_capital"])
INT = main.config_da_regiao(CFG, CFG["mercado"]["regions"]["piracicaba"])

# Valores fixos: os reais mudam a cada calibragem.
for _cfg, _bairro in ((SP, "Moema"), (INT, "Centro")):
    _cfg["bairros_referencia"] = {**_cfg["bairros_referencia"],
                                  _bairro: {"compra_m2": 12_000 if _cfg is SP else 5_500, "aluguel_m2": 80 if _cfg is SP else 38}}


def anuncio(**kw):
    base = dict(id="1", titulo="Apto", bairro="Moema", cidade="São Paulo", url="http://x/1",
                fonte="quintoandar", preco=450_000, area=60, quartos=2, banheiros=1, vagas=1,
                condominio=600, lat=-23.600, lng=-46.668, endereco="Rua A")
    return Listing(**{**base, **kw})


def do_interior(**kw):
    return anuncio(**{**dict(cidade="Piracicaba", bairro="Centro", preco=300_000, area=90,
                             lat=-22.73, lng=-47.65), **kw})


# ── Filtros e nota ───────────────────────────────────────────

def test_anuncio_bom_passa():
    r = mercado.avaliar(anuncio(), SP)
    assert r.passou and 60 <= r.score <= 100
    assert r.score == round(sum(r.breakdown.values()))


@pytest.mark.parametrize("mudanca, motivo", [
    (dict(cidade="São José dos Campos"),   "Outra cidade"),
    (dict(cidade=""),                      "Outra cidade"),
    (dict(bairro="Tatuapé"),               "Bairro fora"),
    (dict(preco=None),                     "Sem preço"),
    (dict(area=None),                      "Sem preço"),
    (dict(preco=500_001),                  "Preço fora"),
    (dict(preco=279_999),                  "Preço fora"),
    (dict(area=39),                        "Área"),
    (dict(quartos=0),                      "Menos quartos"),
    (dict(condominio=1501),                "Condomínio"),
    (dict(lat=-23.600, lng=-46.620),       "Longe"),
    (dict(area=45, preco=500_000),         "Desconto"),
    (dict(area=7240),                      "Dado suspeito"),
])
def test_filtros(mudanca, motivo):
    r = mercado.avaliar(anuncio(**mudanca), SP)
    assert not r.passou and r.motivo_reprovacao.startswith(motivo)


def test_mais_perto_vale_mais():
    perto = mercado.avaliar(anuncio(lat=-23.590, lng=-46.675), SP)
    longe = mercado.avaliar(anuncio(lat=-23.610, lng=-46.660), SP)
    assert perto.score > longe.score


def test_interior_nao_tem_distancia():
    r = mercado.avaliar(do_interior(), INT)
    assert "distancia" not in r.breakdown and r.distancia_km is None and r.score > 0


def test_distancia_desconhecida_passa_com_nota_neutra():
    r = mercado.avaliar(anuncio(lat=None, lng=None), SP)
    assert r.distancia_km is None and r.breakdown["distancia"] == mercado.PESOS["distancia"] / 2


def test_condominio_omitido_nao_e_premiado():
    assert mercado.avaliar(anuncio(condominio=None), SP).score \
         < mercado.avaliar(anuncio(condominio=300), SP).score


def test_pesos_somam_100():
    assert sum(mercado.PESOS.values()) == 100


# ── Bairro, texto, distância, agrupamento ────────────────────

@pytest.mark.parametrize("texto, esperado", [
    ("Paraíso", "Paraíso"), ("Apartamento em Paraíso, SP", "Paraíso"), ("Jardim Paulista", "Jardim Paulista"),
    ("Jardim Paraíso", None), ("Paraíso do Morumbi", None), ("Alto de Pinheiros", None), ("Vila Moema", None),
])
def test_resolver_bairro(texto, esperado):
    assert resolver_bairro(texto, SP["bairros_referencia"]) == esperado


def test_texto():
    assert extrair_area("46 - 101 m²") == 46    # faixa: vale a menor
    assert sanitizar_placeholder(1) is None and sanitizar_placeholder(-1) is None
    assert sanitizar_placeholder(450) == 450


def test_distancia():
    assert distancia_km(-23.5874, -46.6785, -23.5874, -46.6785) == 0
    assert distancia_km(0, 0, 0, 1) == pytest.approx(111.2, abs=0.1)


def test_agrupar_junta_sem_perder_anuncio():
    rs = [mercado.avaliar(anuncio(**kw), SP) for kw in (
        dict(id="1"), dict(id="2", preco=480_000), dict(id="3", endereco="Rua B"),
        dict(id="4", lat=-23.605), dict(id="5", quartos=3))]
    grupos = agrupar_similares(rs)
    assert [(g.listing.id, [l.id for l in g.similares]) for g in grupos] \
        == [("1", ["2"]), ("3", []), ("4", []), ("5", [])]


# ── Memória e histórico ──────────────────────────────────────

def test_memoria_e_historico(tmp_path):
    db = str(tmp_path / "t.db")
    memoria.inicializar(db); historico.inicializar(db)
    refs = SP["bairros_referencia"]
    memoria.mesclar(db, "SP", [anuncio(id="a")], Listing, refs)
    todos, recuperados = memoria.mesclar(db, "SP", [anuncio(id="b", area=80)], Listing, refs)
    assert {l.id for l in todos} == {"a", "b"} and recuperados == {"quintoandar": 1}
    assert next(l for l in todos if l.id == "a").visto_por_ultimo

    for _ in range(2):   # o mesmo anúncio conta uma vez só
        historico.registrar_listings(db, [anuncio(id=str(i)) for i in range(15)], refs)
    assert historico.mediana_movel(db, "Moema").amostras == 15


# ── Scrapers ─────────────────────────────────────────────────

def test_zap_le_jsonld():
    item = {"name": "Apartamento com 2 quartos em Moema, São Paulo", "url": "https://z/1",
            "offers": {"price": "450000"}, "floorSize": {"value": "60"}, "numberOfBedrooms": 2}
    html = ('<script type="application/ld+json">'
            + json.dumps({"@type": "ItemList", "itemListElement": [{"item": item}]}) + "</script>")
    [l] = zap._parsear_jsonld(html, "ZAP")
    assert (l.bairro, l.cidade, l.preco, l.area, l.quartos) == ("Moema", "São Paulo", 450_000, 60, 2)


def test_olx_le_rsc():
    ads = [{"listId": 9, "url": "https://o/9", "subject": "Apto [novo]", "price": "R$ 450.000",
            "properties": [{"name": "size", "value": "60m²"}, {"name": "condominio", "value": "R$ 1"}],
            "locationDetails": {"neighbourhood": "Moema", "municipality": "São Paulo"}},
           {"publicidade": True}]
    chunk = json.dumps('x:{"ads":' + json.dumps(ads) + ',"y":1}')
    [l] = olx._parsear_pagina(f"<script>self.__next_f.push([1,{chunk}])</script>")
    assert (l.preco, l.area, l.condominio, l.cidade) == (450_000, 60, None, "São Paulo")


def hit(i, origem="TRANSACTIONAL", cidade="Piracicaba"):
    return {"_id": str(i), "origin": origem, "_source": {
        "id": i, "salePrice": 3e5, "area": 60, "bedrooms": 2, "neighbourhood": "Centro", "city": cidade,
        "iptuPlusCondominium": -1, "imageList": ["f.jpg"], "location": {"lat": 1, "lon": 2}}}


def test_quintoandar_link_e_foto_por_tipo():
    proprio, parceiro = (quintoandar._item_para_listing(hit(1, o)) for o in ("TRANSACTIONAL", "CLASSIFIED"))
    assert "/imovel/1/" in proprio.url and "fit-in" in proprio.fotos[0]
    assert "/classificado/1/" in parceiro.url and "v2/med" in parceiro.fotos[0]
    assert proprio.condominio is None


def test_quintoandar_divide_area_grande_e_descarta_outra_cidade():
    def post(url, json, headers, timeout):
        v, o = json["filters"]["location"]["viewport"], json["pagination"]["offset"]
        total = round(8000 * (v["north"] - v["south"]) * (v["east"] - v["west"]))
        assert o + json["pagination"]["pageSize"] <= 1000
        ids = range(o, min(o + 50, total))
        r = MagicMock()
        r.json.return_value = {"hits": {"total": {"value": total}, "hits": [
            hit(f"{v['north']}/{v['east']}/{i}", cidade="Americana" if i == 0 else "Piracicaba") for i in ids]}}
        return r
    cfg = {**INT, "mercado": {**INT["mercado"], "quintoandar": {
        "slug": "s", "coordenada": {}, "areas": {"a": dict(north=0.5, south=0, east=0.5, west=0)}}}}
    with patch.object(quintoandar.requests, "post", post), patch.object(quintoandar.time, "sleep"):
        assert len(quintoandar.buscar(cfg)) == 2000 - 2   # dividiu em 2; 1 de Americana em cada


def test_bloqueio_aparece_no_painel():
    resp = MagicMock(status_code=403, text="", headers={})
    sessao = MagicMock(); sessao.get.return_value = resp; sessao.post.return_value = resp
    with patch.object(zap, "_criar_sessao", return_value=sessao):
        assert main._coletar_fonte("ZAP", zap.buscar, SP) == ([], "bloqueada (HTTP 403) na pág. 1")
    assert main._coletar_fonte("Caixa", caixa_leilao._listar_ids, sessao, "SP", "1", "2") \
        == ([], "bloqueada (HTTP 403)")
    with patch.object(quintoandar.requests, "post", side_effect=requests.ConnectionError):
        assert main._coletar_fonte("QA", quintoandar.buscar, INT)[1].startswith("erro de coleta")


# ── Leilão e página ──────────────────────────────────────────

def lote(**kw):
    base = dict(id="1", preco=200_000, avaliacao=400_000, modalidade="2º Leilão", situacao="Desocupado",
                estado="SP", url_edital="http://e/1", cidade="SAO PAULO", bairro="Moema", area=60)
    return LeilaoListing(**{**base, **kw})


def test_leilao():
    assert leilao.avaliar(lote(), CFG).passou
    for ruim in (dict(situacao="Ocupado"), dict(possui_contencioso=True), dict(preco=350_000)):
        assert not leilao.avaliar(lote(**ruim), CFG).passou
    assert any("ocupação" in a for a in leilao.avaliar(lote(situacao="Desconhecida"), CFG).alertas)
    r = leilao.avaliar(lote(), CFG)
    assert list(main._agrupar_leilao_por_cidade([r], ["São Paulo"])) == ["São Paulo"]


def test_pagina_e_cache_do_outro_tier(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    r = mercado.avaliar(anuncio(titulo="<b>oi</b>"), SP)
    r.similares = [anuncio(id="2", url="http://x/2")]
    dashboard.salvar_e_abrir(resultados_mercado={"São Paulo": [r]}, abrir=False,
                             saude_mercado=[{"escopo": "SP", "fonte": "OLX", "coletados": 0, "erro": "bloqueada"}])
    dashboard.salvar_e_abrir(resultados_leilao={"São Paulo": [leilao.avaliar(lote(), CFG)]}, abrir=False)
    html = (tmp_path / "data/dashboard.html").read_text(encoding="utf-8")
    assert "Mercado (1)" in html and "Leilão (1)" in html and "bloqueada" in html
    assert "&lt;b&gt;oi" in html and "km do trabalho" in html and 'href="http://x/2"' in html
