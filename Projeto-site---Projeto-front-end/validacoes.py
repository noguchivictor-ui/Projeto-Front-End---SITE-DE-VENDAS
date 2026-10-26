
def validar_nomeCliente(nome_cliente):
    if not nome_cliente or not nome_cliente.strip():
        return False, "O nome é obrigatório!"

    if len(nome_cliente.strip()) < 3:
        return False, "O nome deve ter pelo menos 3 caracteres."

    return True, ""


def validar_nomeProduto(nome_produto):
    if not nome_produto or not nome_produto.strip():
        return False, "O nome é obrigatório!"

    if len(nome_produto.strip()) < 3:
        return False, "O nome deve ter pelo menos 3 caracteres."

    return True, ""


def validar_telefone(telefone):
    if not telefone:
        return False, "O telefone é obrigatório!"

    if not telefone.isdigit() or len(telefone) not in (10, 11):
        return False, "Telefone inválido. Deve conter 10 ou 11 dígitos numéricos."

    return True, ""


def validar_cep(cep):
    if not cep:
        return False, "O CEP é obrigatório!"

    if len(cep) != 8 or not cep.isdigit():
        return False, "CEP inválido. Deve conter 8 dígitos numéricos."

    return True, ""


def validar_endereco(endereco):
    if not endereco or not endereco.strip():
        return False, "O endereço é obrigatório!"

    return True, ""


def validar_preco(preco):
    try:
        preco = float(str(preco).strip().replace(",", "."))

        if preco <= 0:
            return False, "O preço deve ser maior do que zero."

        return True, ""

    except (ValueError, TypeError):
        return False, "Preço inválido."


def validar_estoque(estoque):
    try:
        estoque = int(estoque)

        if estoque < 0:
            return False, "O estoque não pode ser negativo."

        return True, ""

    except (ValueError, TypeError):
        return False, "Estoque inválido."


def validar_produto(nome_produto, preco, estoque):
    valido, mensagem = validar_nomeProduto(nome_produto)

    if not valido:
        return False, mensagem

    valido, mensagem = validar_preco(preco)

    if not valido:
        return False, mensagem

    valido, mensagem = validar_estoque(estoque)

    if not valido:
        return False, mensagem

    return True, ""


def validar_cpf(cpf):
    if not cpf:
        return False, "O CPF é obrigatório!"

    if len(cpf) != 11 or not cpf.isdigit():
        return False, "CPF inválido. Deve conter 11 dígitos numéricos."

    return True, ""


def validar_quantidade(quantidade):
    try:
        quantidade = int(quantidade)

        if quantidade <= 0:
            return False, "A quantidade deve ser maior do que zero."

        return True, ""

    except (ValueError, TypeError):
        return False, "Quantidade inválida."


def validar_desconto(desconto):
    try:
        desconto = float(desconto)

        if desconto < 0:
            return False, "O desconto não pode ser negativo."

        return True, ""

    except (ValueError, TypeError):
        return False, "Desconto inválido."


def validar_valor_total(valor_total):
    try:
        valor_total = float(valor_total)

        if valor_total < 0:
            return False, "O valor total não pode ser negativo."

        return True, ""

    except (ValueError, TypeError):
        return False, "Valor total inválido."



import re

def validar_email(email):
    if not email or not email.strip():
        return False, "O e-mail é obrigatório."

    email = email.strip()

    if len(email) > 254:
        return False, "O e-mail é muito longo."

    formato_email = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"

    if not re.match(formato_email, email):
        return False, "Informe um e-mail válido."

    return True, ""


def validar_senha(senha):
    if not senha:
        return False, "A senha é obrigatória."

    if len(senha) < 12:
        return False, "A senha deve ter pelo menos 12 caracteres."

    if len(senha) > 128:
        return False, "A senha deve ter no máximo 128 caracteres."

    return True, ""
