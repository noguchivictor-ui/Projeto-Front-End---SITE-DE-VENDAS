def validar_nomeCliente(nome_cliente):
    if not nome_cliente: 
        return False, "O nome é obrigatório!"
    if len(nome_cliente) < 3:
        return False, "O nome deve ter pelo menos 3 caracteres."
    return True, ""

def validar_nomeProduto(nome_produto):
    if not nome_produto: 
        return False, "O nome é obrigatório!"
    if len(nome_produto) < 3:
        return False, "O nome deve ter pelo menos 3 caracteres."
    return True, ""

def validar_telefone(telefone):
    if not telefone:
        return False, "O telefone é obrigatório!"
    if len(telefone) < 10 or len(telefone) > 11:
        return False, "Telefone inválido. Deve conter 10 ou 11 dígitos numéricos."
    if not telefone.isdigit():
        return False, "Telefone inválido. Deve conter apenas dígitos numéricos."
    return True, ""

def validar_cep(cep):
    if not cep:
        return False, "O CEP é obrigatório!"
    if len(cep) != 8 or not cep.isdigit():
        return False, "CEP inválido. Deve conter 8 dígitos numéricos."
    return True, ""

def validar_endereco(endereco):
    if not endereco:
        return False, "O endereço é obrigatório!"
    return True, ""

def validar_preco(preco):
    try: 
        preco = float(preco)
        if preco <= 0:
            return False, "Preço deve ser maior do que 0."
        return True, ""
    except (ValueError, TypeError):
        return False, "Preço invalido."

def validar_estoque(estoque):
    try: 
        estoque = int(estoque)
        if estoque < 0:
            return False, "Estoque não pode ser negativo."
        return True, ""
    except (ValueError, TypeError):
        return False, "Estoque invalido."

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
            return False, "Quantidade deve ser maior do que 0."
        return True, ""
    except (ValueError, TypeError):
        return False, "Quantidade invalida."

def validar_desconto(desconto):
    try: 
        desconto = float(desconto)
        if desconto < 0:
            return False, "Desconto não pode ser negativo."
        return True, ""
    except (ValueError, TypeError):
        return False, "Desconto invalido."

def validar_valor_total(valor_total):
    try: 
        valor_total = float(valor_total)
        if valor_total < 0:
            return False, "Valor total não pode ser negativo."
        return True, ""
    except (ValueError, TypeError):
        return False, "Valor total invalido."