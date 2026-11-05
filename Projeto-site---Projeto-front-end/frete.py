"""
Cálculo de frete por distância, SEM serviços pagos.


Fluxo:
  1. O CEP vira coordenadas (latitude/longitude) usando serviços gratuitos:
     BrasilAPI -> Nominatim (OpenStreetMap) -> ViaCEP + Nominatim.
  2. A distância em linha reta (km) entre a loja e o cliente é calculada
     pela fórmula de Haversine.
  3. A distância é procurada nas faixas cadastradas pelo administrador.
     Se não achar faixa (ou não conseguir localizar o CEP), usa o frete fixo.
"""
import json
import math
import re
import urllib.parse
import urllib.request


USER_AGENT = "PapelariaVomaria/1.0 (calculo-de-frete)"
TIMEOUT = 6
_cache = {}




def somente_cep(texto):
    return re.sub(r"\D", "", str(texto or ""))[:8]




def _pegar_json(url):
    requisicao = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
    )
    with urllib.request.urlopen(requisicao, timeout=TIMEOUT) as resposta:
        return json.loads(resposta.read().decode("utf-8"))




def _como_numero(valor):
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return None
    return numero if math.isfinite(numero) else None




def _nominatim(**parametros):
    parametros.update({"format": "json", "limit": 1, "countrycodes": "br"})
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(parametros)
    dados = _pegar_json(url)
    if dados:
        lat = _como_numero(dados[0].get("lat"))
        lon = _como_numero(dados[0].get("lon"))
        if lat is not None and lon is not None:
            return lat, lon
    return None




def _buscar_coordenadas(cep):
    # 1) BrasilAPI (às vezes já devolve latitude/longitude)
    try:
        dados = _pegar_json(f"https://brasilapi.com.br/api/cep/v2/{cep}")
        coord = (dados.get("location") or {}).get("coordinates") or {}
        lat = _como_numero(coord.get("latitude"))
        lon = _como_numero(coord.get("longitude"))
        if lat is not None and lon is not None:
            return lat, lon
    except Exception:
        pass


    # 2) Nominatim pelo CEP
    try:
        achou = _nominatim(postalcode=f"{cep[:5]}-{cep[5:]}", country="Brazil")
        if achou:
            return achou
    except Exception:
        pass


    # 3) ViaCEP (rua/cidade) + Nominatim
    try:
        via = _pegar_json(f"https://viacep.com.br/ws/{cep}/json/")
        if not via.get("erro"):
            rua = via.get("logradouro") or ""
            cidade = via.get("localidade") or ""
            uf = via.get("uf") or ""
            if rua:
                achou = _nominatim(street=rua, city=cidade, state=uf, country="Brazil")
                if achou:
                    return achou
            if cidade:
                return _nominatim(city=cidade, state=uf, country="Brazil")
    except Exception:
        pass


    return None




def coordenadas_do_cep(cep):
    """Devolve (lat, lon) ou None. Guarda o resultado em memória."""
    cep = somente_cep(cep)
    if len(cep) != 8:
        return None
    if cep not in _cache:
        resultado = _buscar_coordenadas(cep)
        if resultado is not None:       # não guarda falhas
            _cache[cep] = resultado
        return resultado
    return _cache[cep]




def distancia_km(origem, destino):
    """Distância em linha reta (Haversine)."""
    lat1, lon1 = map(math.radians, origem)
    lat2, lon2 = map(math.radians, destino)
    a = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 6371.0088 * 2 * math.asin(math.sqrt(a))




def ler_faixas(texto):
    """Lê o JSON salvo na configuração e devolve faixas válidas e ordenadas."""
    try:
        bruto = json.loads(texto or "[]")
    except (TypeError, ValueError):
        return []
    faixas = []
    for item in bruto if isinstance(bruto, list) else []:
        try:
            de = float(item["de"])
            ate = float(item["ate"])
            valor = float(item["valor"])
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= de < ate and valor >= 0:
            faixas.append({"de": de, "ate": ate, "valor": round(valor, 2)})
    return sorted(faixas, key=lambda f: f["de"])




def _frete_fixo(config):
    try:
        valor = float(str(config.get("frete_fixo", "0")).replace(",", "."))
    except (TypeError, ValueError):
        return 0.0
    return round(valor, 2) if math.isfinite(valor) and valor >= 0 else 0.0




def calcular_frete(config, cep_cliente=None):
    """
    Devolve {"valor": float, "distancia_km": float|None, "motivo": str}.
    motivo: "faixa", "padrao_sem_cep", "padrao_sem_faixa" ou "padrao_sem_origem".
    """
    padrao = _frete_fixo(config)
    faixas = ler_faixas(config.get("frete_faixas"))


    if not faixas:
        return {"valor": padrao, "distancia_km": None, "motivo": "padrao_sem_faixa"}


    lat = _como_numero(config.get("frete_origem_lat"))
    lon = _como_numero(config.get("frete_origem_lon"))
    if lat is None or lon is None:
        return {"valor": padrao, "distancia_km": None, "motivo": "padrao_sem_origem"}


    destino = coordenadas_do_cep(cep_cliente) if cep_cliente else None
    if destino is None:
        return {"valor": padrao, "distancia_km": None, "motivo": "padrao_sem_cep"}


    km = round(distancia_km((lat, lon), destino), 1)


    # Procura a primeira faixa cujo limite ("ate") alcança a distância.
    # Assim, buracos entre faixas (ex.: 5-10 km e 11-30 km, e o caso de
    # 10,5 km) e distâncias menores que a primeira faixa (ex.: 2 km)
    # também recebem o valor da faixa correspondente.
    for faixa in faixas:
        if km <= faixa["ate"]:
            return {"valor": faixa["valor"], "distancia_km": km, "motivo": "faixa"}


    # Mais longe que a última faixa: usa o frete padrão.
    return {"valor": padrao, "distancia_km": km, "motivo": "padrao_fora_area"}
