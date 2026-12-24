# Domus (imovel-bot)

Busca apartamentos à venda em bairros escolhidos de São Paulo, Campinas e
Piracicaba, dá uma nota de 0 a 100 e publica os melhores em
https://pedrozak.github.io/imovel-bot/. Também acompanha leilões da Caixa e da
Resale. O objetivo é achar imóvel abaixo do valor real do bairro, não só
anúncio barato.

## Usar

No celular ou no navegador, abra o site e toque em **⟳**. Isso dispara o
workflow `rodar-bot.yml` com um token do GitHub que você cria em ⚙ e que fica
só no seu navegador. Também dá para rodar em **Actions → Run workflow**. O tier
1 é o mercado e o 3 é o leilão.

OLX, ZAP, VivaReal e Caixa recusam o GitHub Actions; de uma conexão residencial
funcionam. O painel **Fontes** do site mostra quem respondeu.

## Instalar e rodar no PC

```powershell
python -m venv "$env:USERPROFILE\venvs\imovel-bot"
& "$env:USERPROFILE\venvs\imovel-bot\Scripts\pip.exe" install -r requirements.txt pytest
```

Depois, `testar.bat` abre um menu, ou:

```powershell
python main.py              # mercado
python main.py --tier 3     # leilão
python -m calibragem.calibrar
python -m pytest
```

O resultado fica em `data/dashboard.html`.

## O que ajustar

Tudo em `config.yaml`; o que está numa região vale sobre o padrão.

| Campo | O que faz |
|---|---|
| `raio_max_km` | Distância máxima do trabalho, em linha reta (só São Paulo) |
| `preco_min`, `preco_max`, `condominio_max`, `area_min` | Limites do anúncio |
| `desconto_min_pct` | Quanto precisa estar abaixo da referência do bairro |
| `score_minimo` | Nota mínima para aparecer |
| `bairros_referencia` | Bairros aceitos. Bairro novo precisa estar coberto por uma caixa em `quintoandar.areas` |

## A nota

| Critério | Peso | Zero ponto | Peso cheio |
|---|---|---|---|
| Preço/m² abaixo da referência | 35 | 0% | 45% |
| Distância do trabalho (só SP) | 20 | no limite do raio | até 1 km |
| Retorno com aluguel, ao mês | 15 | 0,4% | 1,0% |
| Condomínio | 15 | no teto | até R$ 400 |
| Metragem | 10 | 40 m² | 80 m² |
| Vaga | 5 | sem | com |

Entre os extremos a pontuação é proporcional. No interior não há distância e a
nota é a proporção dos outros pontos. Os pesos ficam em `scorers/mercado.py`.

## Referência de preço

São Paulo usa o Atlas (ITBI, preço de venda real). Campinas e Piracicaba não têm
fonte pública: valem as estimativas do `config.yaml` até haver 15 anúncios do
bairro em 60 dias, e então a mediana deles. A calibragem roda em toda busca e no
dia 1º de cada mês, e grava `referencias_calibradas.yaml`.
