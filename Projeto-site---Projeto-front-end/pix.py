import re
import unicodedata


def crc16(texto):
    crc = 0xFFFF
    for byte in texto.encode("utf-8"):
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return f"{crc:04X}"


def _campo(id_, valor):
    return f"{id_}{len(valor):02d}{valor}"


def _limpar(texto, limite):
    texto = unicodedata.normalize("NFKD", str(texto or ""))
    texto = texto.encode("ascii", "ignore").decode("ascii")
    texto = re.sub(r"[^A-Za-z0-9 ]", "", texto).strip()
    return texto[:limite]


def _cpf_valido(c):
    if len(c) != 11 or len(set(c)) == 1:
        return False
    for n in (9, 10):
        soma = sum(int(c[i]) * (n + 1 - i) for i in range(n))
        if (soma * 10) % 11 % 10 != int(c[n]):
            return False
    return True


def normalizar_chave(chave):
    """
    Deixa a chave no formato exigido pelos bancos:
    e-mail em minúsculas, celular com +55, CPF/CNPJ só com números.
    """
    chave = str(chave or "").strip()
    if "@" in chave:
        return chave.lower()

    if re.fullmatch(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", chave):
        return chave.lower()                       # chave aleatória

    digitos = re.sub(r"\D", "", chave)

    if chave.startswith("+"):
        return "+" + digitos                       # celular já com código
    if len(digitos) == 14:
        return digitos                             # CNPJ
    if len(digitos) == 11:
        # 11 dígitos pode ser CPF ou celular: CPF válido vence.
        return digitos if _cpf_valido(digitos) else "+55" + digitos
    if len(digitos) in (10, 12, 13):
        return "+" + digitos if digitos.startswith("55") else "+55" + digitos
    return chave


def gerar_payload_pix(chave, nome, cidade, valor=None, txid="***"):
    chave = normalizar_chave(chave)
    if not chave:
        raise ValueError("Chave Pix não configurada.")

    conta = _campo("00", "br.gov.bcb.pix") + _campo("01", chave)
    nome = _limpar(nome, 25) or "LOJA"
    cidade = _limpar(cidade, 15) or "BRASIL"
    txid = re.sub(r"[^A-Za-z0-9]", "", str(txid or ""))[:25] or "***"

    partes = [
        _campo("00", "01"),
        _campo("26", conta),
        _campo("52", "0000"),
        _campo("53", "986"),
    ]
    if valor is not None:
        partes.append(_campo("54", f"{float(valor):.2f}"))
    partes += [
        _campo("58", "BR"),
        _campo("59", nome),
        _campo("60", cidade),
        _campo("62", _campo("05", txid)),
    ]
    corpo = "".join(partes) + "6304"
    return corpo + crc16(corpo)