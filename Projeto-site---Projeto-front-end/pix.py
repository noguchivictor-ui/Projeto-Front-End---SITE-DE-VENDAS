
import re
import unicodedata
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


# ============================================================
# CONFIGURAÇÕES DO PIX
# ============================================================

CHAVE_PADRAO = "cpf"


# ============================================================
# VALIDAÇÃO DE CPF
# ============================================================

def cpf_valido(cpf):
    cpf = re.sub(r"\D", "", str(cpf or ""))

    if len(cpf) != 11 or len(set(cpf)) == 1:
        return False

    for quantidade in (9, 10):
        soma = sum(
            int(cpf[i]) * (quantidade + 1 - i)
            for i in range(quantidade)
        )

        digito = (soma * 10) % 11 % 10

        if digito != int(cpf[quantidade]):
            return False

    return True


# ============================================================
# NORMALIZAÇÃO DA CHAVE PIX
# ============================================================

def normalizar_chave(chave, tipo=CHAVE_PADRAO):
    chave = str(chave or "").strip()
    tipo = str(tipo or CHAVE_PADRAO).strip().lower()

    if not chave:
        raise ValueError("Chave Pix não configurada.")

    if tipo == "cpf":
        digitos = re.sub(r"\D", "", chave)

        if not cpf_valido(digitos):
            raise ValueError("A chave Pix CPF informada é inválida.")

        return digitos

    if tipo == "cnpj":
        digitos = re.sub(r"\D", "", chave)

        if len(digitos) != 14 or len(set(digitos)) == 1:
            raise ValueError("A chave Pix CNPJ informada é inválida.")

        return digitos

    if tipo == "email":
        email = chave.lower()

        if len(email) > 77 or not re.fullmatch(
            r"[^@\s]+@[^@\s]+\.[^@\s]+",
            email
        ):
            raise ValueError("A chave Pix de e-mail é inválida.")

        return email

    if tipo == "telefone":
        digitos = re.sub(r"\D", "", chave)

        if len(digitos) in (10, 11):
            digitos = "55" + digitos

        if not 12 <= len(digitos) <= 13 or not digitos.startswith("55"):
            raise ValueError("A chave Pix de telefone é inválida.")

        return "+" + digitos

    if tipo == "aleatoria":
        chave = chave.lower()

        if not re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
            chave
        ):
            raise ValueError("A chave Pix aleatória é inválida.")

        return chave

    raise ValueError("Tipo de chave Pix não reconhecido.")


# ============================================================
# LIMPEZA DOS DADOS DO RECEBEDOR
# ============================================================

def limpar_texto(texto, limite):
    texto = unicodedata.normalize(
        "NFKD",
        str(texto or "")
    )

    texto = texto.encode(
        "ascii",
        "ignore"
    ).decode("ascii")

    texto = re.sub(
        r"[^A-Za-z0-9 ]",
        "",
        texto
    )

    texto = re.sub(r"\s+", " ", texto).strip().upper()

    return texto[:limite]


# ============================================================
# CAMPOS EMV
# ============================================================

def campo_pix(identificador, valor):
    valor = str(valor)

    try:
        tamanho = len(valor.encode("ascii"))
    except UnicodeEncodeError:
        raise ValueError("O conteúdo do Pix contém caracteres inválidos.")

    if tamanho > 99:
        raise ValueError("Campo Pix excedeu o tamanho permitido.")

    return f"{identificador}{tamanho:02d}{valor}"


# ============================================================
# CRC16-CCITT
# ============================================================

def crc16(texto):
    crc = 0xFFFF

    for byte in texto.encode("ascii"):
        crc ^= byte << 8

        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF

    return f"{crc:04X}"


# ============================================================
# FORMATAÇÃO DO VALOR
# ============================================================

def formatar_valor_pix(valor):
    try:
        valor_decimal = Decimal(str(valor))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Valor do Pix inválido.")

    if not valor_decimal.is_finite() or valor_decimal <= 0:
        raise ValueError("O valor do Pix deve ser maior que zero.")

    valor_decimal = valor_decimal.quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP
    )

    valor_formatado = format(valor_decimal, ".2f")

    if len(valor_formatado) > 13:
        raise ValueError("Valor do Pix excede o limite permitido.")

    return valor_formatado


# ============================================================
# GERAÇÃO DO PIX COPIA E COLA
# ============================================================

def gerar_payload_pix(
    chave,
    nome,
    cidade,
    valor=None,
    txid="***",
    tipo_chave=CHAVE_PADRAO
):
    chave = normalizar_chave(
        chave,
        tipo_chave
    )

    nome = limpar_texto(nome, 25)
    cidade = limpar_texto(cidade, 15)

    if not nome:
        raise ValueError("Informe o nome do recebedor.")

    if not cidade:
        raise ValueError("Informe a cidade do recebedor.")

    txid = re.sub(
        r"[^A-Za-z0-9]",
        "",
        str(txid or "").upper()
    )[:25]

    if not txid:
        txid = "***"

    # Identificação da conta Pix do recebedor
    conta_pix = (
        campo_pix("00", "br.gov.bcb.pix")
        + campo_pix("01", chave)
    )

    partes = [
        campo_pix("00", "01"),
        campo_pix("26", conta_pix),
        campo_pix("52", "0000"),
        campo_pix("53", "986"),
    ]

    # Inclui o valor fixo do pedido
    if valor is not None:
        partes.append(
            campo_pix(
                "54",
                formatar_valor_pix(valor)
            )
        )

    partes.extend([
        campo_pix("58", "BR"),
        campo_pix("59", nome),
        campo_pix("60", cidade),
        campo_pix(
            "62",
            campo_pix("05", txid)
        ),
    ])

    # O CRC é calculado incluindo o identificador 6304
    corpo = "".join(partes) + "6304"

    return corpo + crc16(corpo)
