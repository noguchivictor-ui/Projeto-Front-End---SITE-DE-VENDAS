
import json
import re
import secrets
import urllib.error
import urllib.request
import uuid
from datetime import datetime

import banco_loja
import pix

PROVEDORES = {
    "estatico": "Pix estático (chave Pix, sem API)",
    "mercadopago": "Mercado Pago (QR dinâmico automático)",
    "asaas": "Asaas (QR dinâmico automático)",
    "manual": "Manual (sem QR, combinar pelo WhatsApp)",
}

TIPOS_CHAVE = {
    "auto": "Detectar automaticamente",
    "cpf": "CPF",
    "cnpj": "CNPJ",
    "email": "E-mail",
    "telefone": "Telefone",
    "aleatoria": "Chave aleatória",
}

TIMEOUT = 12  # segundos para falar com o provedor

MP_URL = "https://api.mercadopago.com"
ASAAS_URL = "https://api.asaas.com/v3"
ASAAS_URL_SANDBOX = "https://api-sandbox.asaas.com/v3"

# Permite apontar os provedores para um servidor falso nos testes.
URL_OVERRIDE = {}


class ErroProvedor(Exception):
    """Falha ao falar com o provedor de pagamento."""


# ============================================================
# TABELA DE COBRANÇAS
# ============================================================

def garantir_tabela():
    conn = banco_loja._conectar()
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cobranca_pix (
                id_pedido   INTEGER PRIMARY KEY,
                provedor    TEXT NOT NULL,
                id_externo  TEXT,
                copia_cola  TEXT,
                qr_base64   TEXT,
                valor       REAL,
                status      TEXT DEFAULT 'pendente',
                criado_em   TEXT
            )
        """)
        conn.commit()
    finally:
        conn.close()


def buscar_cobranca(id_pedido):
    garantir_tabela()
    conn = banco_loja._conectar()
    try:
        return conn.execute(
            "SELECT * FROM cobranca_pix WHERE id_pedido = ?", (id_pedido,)
        ).fetchone()
    finally:
        conn.close()


def buscar_cobranca_externa(provedor, id_externo):
    garantir_tabela()
    conn = banco_loja._conectar()
    try:
        return conn.execute(
            "SELECT * FROM cobranca_pix WHERE provedor = ? AND id_externo = ?",
            (provedor, str(id_externo)),
        ).fetchone()
    finally:
        conn.close()


def _salvar_cobranca(id_pedido, provedor, id_externo, copia_cola, qr_base64, valor):
    garantir_tabela()
    conn = banco_loja._conectar()
    try:
        conn.execute("""
            INSERT OR REPLACE INTO cobranca_pix
                (id_pedido, provedor, id_externo, copia_cola, qr_base64,
                 valor, status, criado_em)
            VALUES (?, ?, ?, ?, ?, ?, 'pendente', ?)
        """, (id_pedido, provedor, id_externo, copia_cola, qr_base64, valor,
              datetime.now().isoformat(timespec="seconds")))
        conn.commit()
    finally:
        conn.close()


def _marcar_cobranca(id_pedido, status):
    conn = banco_loja._conectar()
    try:
        conn.execute("UPDATE cobranca_pix SET status = ? WHERE id_pedido = ?",
                     (status, id_pedido))
        conn.commit()
    finally:
        conn.close()


# ============================================================
# CHAVE PIX: DETECÇÃO E VALIDAÇÃO
# ============================================================

_UUID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def detectar_tipo_chave(chave):
    chave = str(chave or "").strip()
    if "@" in chave:
        return "email"
    if _UUID.match(chave):
        return "aleatoria"
    if chave.startswith("+"):
        return "telefone"
    digitos = re.sub(r"\D", "", chave)
    if len(digitos) == 14:
        return "cnpj"
    if len(digitos) == 11:
        return "cpf" if pix.cpf_valido(digitos) else "telefone"
    if len(digitos) in (10, 12, 13):
        return "telefone"
    return None


def validar_chave(chave, tipo="auto"):
    """Devolve (chave_normalizada, tipo) ou levanta ValueError com mensagem clara."""
    if not str(chave or "").strip():
        raise ValueError("Informe a chave Pix.")
    if tipo in (None, "", "auto"):
        tipo = detectar_tipo_chave(chave)
        if tipo is None:
            raise ValueError(
                "Não consegui identificar o tipo da chave Pix. Escolha o tipo manualmente.")
    return pix.normalizar_chave(chave, tipo), tipo


def gerar_pix_estatico(config, id_pedido, valor):
    chave, _ = validar_chave(config.get("pix_chave"), config.get("pix_tipo_chave", "auto"))
    nome = config.get("pix_nome") or config.get("nome_loja")
    # Pix estático: o txid precisa ser "***". Muitos bancos recusam o
    # pagamento ("Pix não processado") quando vem um txid próprio, como
    # "PED28", porque a chave não tem cobrança registrada com esse id.
    # A conferência do pedido continua sendo feita pelo comprovante.
    return pix.gerar_payload_pix(
        chave, nome, config.get("pix_cidade"), valor,
        "***", tipo_chave=_tipo_efetivo(config))


def _tipo_efetivo(config):
    t = config.get("pix_tipo_chave", "auto")
    return detectar_tipo_chave(config.get("pix_chave")) if t in (None, "", "auto") else t


# ============================================================
# HTTP
# ============================================================

def _http(metodo, url, headers=None, corpo=None):
    dados = json.dumps(corpo).encode("utf-8") if corpo is not None else None
    cab = {"Accept": "application/json", "User-Agent": "LojaPix/1.0"}
    if dados is not None:
        cab["Content-Type"] = "application/json"
    cab.update(headers or {})
    req = urllib.request.Request(url, data=dados, headers=cab, method=metodo)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            texto = r.read().decode("utf-8") or "{}"
            return json.loads(texto)
    except urllib.error.HTTPError as e:
        detalhe = ""
        try:
            detalhe = e.read().decode("utf-8")[:300]
        except Exception:
            pass
        raise ErroProvedor(f"HTTP {e.code} {detalhe}")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise ErroProvedor(f"Sem conexão com o provedor: {e}")


def _base(provedor, config):
    if provedor in URL_OVERRIDE:
        return URL_OVERRIDE[provedor]
    if provedor == "mercadopago":
        return MP_URL
    return ASAAS_URL_SANDBOX if config.get("pix_asaas_sandbox") == "1" else ASAAS_URL


# ============================================================
# MERCADO PAGO
# ============================================================

def _mp_headers(config, idem=None):
    token = (config.get("pix_mp_token") or "").strip()
    if not token:
        raise ErroProvedor("Access Token do Mercado Pago não configurado.")
    h = {"Authorization": f"Bearer {token}"}
    if idem:
        h["X-Idempotency-Key"] = idem
    return h


def _mp_criar(config, id_pedido, valor, cliente, url_webhook):
    corpo = {
        "transaction_amount": round(float(valor), 2),
        "description": f"Pedido #{id_pedido}",
        "payment_method_id": "pix",
        "external_reference": str(id_pedido),
        "payer": {"email": cliente.get("email") or "cliente@example.com"},
    }
    if url_webhook:
        corpo["notification_url"] = url_webhook
    r = _http("POST", _base("mercadopago", config) + "/v1/payments",
              _mp_headers(config, f"pedido-{id_pedido}-{uuid.uuid4().hex[:8]}"), corpo)
    dados = (r.get("point_of_interaction") or {}).get("transaction_data") or {}
    if not dados.get("qr_code"):
        raise ErroProvedor("Mercado Pago não devolveu o código Pix.")
    return str(r["id"]), dados["qr_code"], dados.get("qr_code_base64")


def _mp_status(config, id_externo):
    r = _http("GET", _base("mercadopago", config) + f"/v1/payments/{id_externo}",
              _mp_headers(config))
    return r.get("status"), r.get("transaction_amount"), r.get("external_reference")


# ============================================================
# ASAAS
# ============================================================

def _asaas_headers(config):
    chave = (config.get("pix_asaas_key") or "").strip()
    if not chave:
        raise ErroProvedor("Chave de API do Asaas não configurada.")
    return {"access_token": chave}


def _asaas_criar(config, id_pedido, valor, cliente, url_webhook):
    base = _base("asaas", config)
    h = _asaas_headers(config)
    cpf = re.sub(r"\D", "", cliente.get("cpf") or "")
    c = _http("POST", base + "/customers", h, {
        "name": cliente.get("nome") or "Cliente",
        "cpfCnpj": cpf,
        "email": cliente.get("email") or None,
        "externalReference": str(cliente.get("id") or ""),
    })
    cobr = _http("POST", base + "/payments", h, {
        "customer": c["id"],
        "billingType": "PIX",
        "value": round(float(valor), 2),
        "dueDate": datetime.now().strftime("%Y-%m-%d"),
        "description": f"Pedido #{id_pedido}",
        "externalReference": str(id_pedido),
    })
    qr = _http("GET", base + f"/payments/{cobr['id']}/pixQrCode", h)
    if not qr.get("payload"):
        raise ErroProvedor("Asaas não devolveu o código Pix (conta sem chave Pix?).")
    return str(cobr["id"]), qr["payload"], qr.get("encodedImage")


def _asaas_status(config, id_externo):
    r = _http("GET", _base("asaas", config) + f"/payments/{id_externo}",
              _asaas_headers(config))
    pago = r.get("status") in ("RECEIVED", "CONFIRMED", "RECEIVED_IN_CASH")
    return ("approved" if pago else r.get("status")), r.get("value"), r.get("externalReference")


# ============================================================
# API PÚBLICA DO MÓDULO
# ============================================================

def obter_ou_criar_cobranca(config, id_pedido, valor, cliente, url_webhook=None):
    """
    Devolve dict: {modo, copia_cola, qr_base64, aviso}
      modo = 'dinamico' | 'estatico' | 'manual' | 'indisponivel'
    Nunca levanta exceção por falha de provedor.
    """
    provedor = config.get("pix_provedor") or "estatico"
    aviso = None

    if provedor in ("mercadopago", "asaas"):
        existente = buscar_cobranca(id_pedido)
        if existente and existente["provedor"] == provedor \
                and abs((existente["valor"] or 0) - float(valor)) < 0.005:
            return {"modo": "dinamico", "copia_cola": existente["copia_cola"],
                    "qr_base64": existente["qr_base64"], "aviso": None}
        try:
            criar = _mp_criar if provedor == "mercadopago" else _asaas_criar
            id_ext, copia, qr = criar(config, id_pedido, valor, cliente, url_webhook)
            _salvar_cobranca(id_pedido, provedor, id_ext, copia, qr, float(valor))
            return {"modo": "dinamico", "copia_cola": copia, "qr_base64": qr, "aviso": None}
        except (ErroProvedor, KeyError, ValueError) as e:
            _log(f"provedor {provedor} falhou no pedido {id_pedido}: {e}")
            aviso = "provedor_falhou"

    if provedor in ("estatico", "mercadopago", "asaas") and config.get("pix_chave"):
        try:
            return {"modo": "estatico", "copia_cola": gerar_pix_estatico(config, id_pedido, valor),
                    "qr_base64": None, "aviso": aviso}
        except ValueError as e:
            _log(f"chave Pix inválida: {e}")

    if provedor == "manual" or config.get("pix_whatsapp"):
        return {"modo": "manual", "copia_cola": None, "qr_base64": None, "aviso": aviso}
    return {"modo": "indisponivel", "copia_cola": None, "qr_base64": None, "aviso": aviso}


def consultar_pago(config, cobranca):
    """Reconsulta o provedor. True se pago e valor confere."""
    try:
        if cobranca["provedor"] == "mercadopago":
            status, valor, ref = _mp_status(config, cobranca["id_externo"])
        elif cobranca["provedor"] == "asaas":
            status, valor, ref = _asaas_status(config, cobranca["id_externo"])
        else:
            return False
    except (ErroProvedor, KeyError, ValueError) as e:
        _log(f"consulta falhou: {e}")
        return False
    if status != "approved":
        return False
    if str(ref) != str(cobranca["id_pedido"]):
        return False
    try:
        return abs(float(valor) - float(cobranca["valor"])) < 0.005
    except (TypeError, ValueError):
        return False


def conferir_e_confirmar(config, id_pedido):
    """Se o provedor diz que pagou, marca o pedido como Pago. Retorna True se está pago."""
    cobranca = buscar_cobranca(id_pedido)
    if cobranca is None:
        return False
    if not consultar_pago(config, cobranca):
        return False
    try:
        banco_loja.confirmar_pagamento_admin(id_pedido, permitir_sem_comprovante=True)
    except ValueError as e:
        _log(f"confirmação do pedido {id_pedido}: {e}")
        return False
    _marcar_cobranca(id_pedido, "pago")
    return True


def novo_token_webhook():
    return secrets.token_urlsafe(24)


def _log(msg):
    try:
        from flask import current_app
        current_app.logger.warning("PAGAMENTOS: %s", msg)
    except Exception:
        print("PAGAMENTOS:", msg)