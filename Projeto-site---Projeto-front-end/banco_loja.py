
import os
import sqlite3
from datetime import datetime


# ============================================================
# CONFIGURAÇÃO DO BANCO DE DADOS
# ============================================================

# Usa o mesmo arquivo loja.db que fica na pasta do projeto.
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "loja.db")

T_PRODUTOS = "produtos"
T_CLIENTES = "clientes"
T_PEDIDOS = "pedido"
T_ITENS = "itens_pedidos"


# ============================================================
# CONEXÃO E AUXILIARES
# ============================================================

def _conectar():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _colunas_tabela(conn, tabela):
    """Retorna os nomes das colunas de uma tabela."""
    resultado = conn.execute(
        f"PRAGMA table_info({tabela})"
    ).fetchall()

    return {linha["name"] for linha in resultado}


def _validar_dados_cliente(dados):
    """Verifica se os dados necessários para a compra foram informados."""
    campos = (
        "nome_cliente",
        "telefone",
        "cpf",
        "cep",
        "endereco",
    )

    for campo in campos:
        valor = dados.get(campo)

        if valor is None or not str(valor).strip():
            raise ValueError(
                f"O campo {campo.replace('_', ' ')} é obrigatório."
            )


def _normalizar_itens(itens):
    """
    Valida e agrupa os itens recebidos.

    Formato esperado:
        [(id_produto, quantidade), ...]
    """
    if not itens:
        raise ValueError("O carrinho está vazio.")

    itens_agrupados = {}

    for item in itens:
        if not isinstance(item, (tuple, list)) or len(item) != 2:
            raise ValueError("Um item do carrinho é inválido.")

        id_produto, quantidade = item

        try:
            id_produto = int(id_produto)
            quantidade = int(quantidade)
        except (TypeError, ValueError):
            raise ValueError("Produto ou quantidade inválidos.")

        if id_produto <= 0:
            raise ValueError("O produto informado é inválido.")

        if quantidade <= 0:
            raise ValueError("A quantidade precisa ser maior que zero.")

        itens_agrupados[id_produto] = (
            itens_agrupados.get(id_produto, 0) + quantidade
        )

    return list(itens_agrupados.items())


# ============================================================
# FINALIZAR COMPRA
# ============================================================

def finalizar_compra(dados, itens, combos=None):
    """
    Cria ou atualiza o cliente, registra o pedido e seus itens,
    calcula os preços a partir do banco e baixa o estoque.

    Tudo acontece em uma única transação.

    Parâmetros:
        dados: dicionário com nome_cliente, telefone, cpf, cep e endereco.
        itens: lista de tuplas (id_produto, quantidade).

    Retorno:
        ID do pedido criado.

    Levanta ValueError se os dados, produtos ou estoques forem inválidos.
    """

    if not isinstance(dados, dict):
        raise ValueError("Os dados do cliente são inválidos.")

    _validar_dados_cliente(dados)
    combos = combos or []

    itens_normalizados = _normalizar_itens(itens) if itens else []

    if not itens_normalizados and not combos:
        raise ValueError("O carrinho está vazio.")

    conn = _conectar()

    try:
        # Inicia uma transação de escrita para evitar compras concorrentes
        # consumirem o mesmo estoque disponível.
        conn.execute("BEGIN IMMEDIATE")

        colunas_produtos = _colunas_tabela(conn, T_PRODUTOS)
        colunas_clientes = _colunas_tabela(conn, T_CLIENTES)

        # Verifica se o banco possui as colunas esperadas.
        colunas_obrigatorias_produtos = {
            "id_produto",
            "nome_produto",
            "preco",
            "estoque",
        }

        if not colunas_obrigatorias_produtos.issubset(colunas_produtos):
            raise RuntimeError(
                "A tabela produtos não possui todas as colunas necessárias."
            )

        colunas_obrigatorias_clientes = {
            "id_cliente",
            "nome_cliente",
            "cpf",
            "telefone",
            "cep",
            "endereco",
        }

        if not colunas_obrigatorias_clientes.issubset(colunas_clientes):
            raise RuntimeError(
                "A tabela clientes não possui todas as colunas necessárias."
            )

        # ----------------------------------------------------
        # 1. Localizar ou cadastrar o cliente pelo CPF
        # ----------------------------------------------------

        cpf = str(dados["cpf"]).strip()

        cliente = conn.execute(
            f"""
            SELECT id_cliente
            FROM {T_CLIENTES}
            WHERE cpf = ?
            """,
            (cpf,),
        ).fetchone()

        nome_cliente = str(dados["nome_cliente"]).strip()
        telefone = str(dados["telefone"]).strip()
        cep = str(dados["cep"]).strip()
        endereco = str(dados["endereco"]).strip()

        if cliente:
            id_cliente = cliente["id_cliente"]

            conn.execute(
                f"""
                UPDATE {T_CLIENTES}
                SET nome_cliente = ?,
                    telefone = ?,
                    cep = ?,
                    endereco = ?
                WHERE id_cliente = ?
                """,
                (
                    nome_cliente,
                    telefone,
                    cep,
                    endereco,
                    id_cliente,
                ),
            )

        else:
            cursor_cliente = conn.execute(
                f"""
                INSERT INTO {T_CLIENTES}
                    (nome_cliente, telefone, cpf, cep, endereco)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    nome_cliente,
                    telefone,
                    cpf,
                    cep,
                    endereco,
                ),
            )

            id_cliente = cursor_cliente.lastrowid

        # ----------------------------------------------------
        # 2. Validar os produtos e calcular o total
        # ----------------------------------------------------

        linhas_pedido = []
        total = 0.0
        # Quanto de cada produto já foi reservado neste pedido.
        reservado = {}

        for id_produto, quantidade in itens_normalizados:
            produto = conn.execute(
                f"""
                SELECT *
                FROM {T_PRODUTOS}
                WHERE id_produto = ?
                """,
                (id_produto,),
            ).fetchone()

            if produto is None:
                raise ValueError(
                    "Um dos produtos do carrinho não existe mais."
                )

            # Produtos inativos não podem ser comprados.
            if (
                "ativo" in colunas_produtos
                and produto["ativo"] != 1
            ):
                raise ValueError(
                    f'O produto "{produto["nome_produto"]}" '
                    "está indisponível."
                )

            estoque = produto["estoque"]

            if estoque is None or quantidade > estoque:
                raise ValueError(
                    f'Estoque insuficiente para '
                    f'"{produto["nome_produto"]}". '
                    f"Disponível: {estoque or 0}."
                )

            preco = float(produto["preco"])

            if preco < 0:
                raise ValueError(
                    f'O preço do produto "{produto["nome_produto"]}" '
                    "é inválido."
                )

            # Se houver preço promocional válido, utiliza-o.
            if "preco_promocional" in colunas_produtos:
                preco_promocional = produto["preco_promocional"]

                if (
                    preco_promocional is not None
                    and float(preco_promocional) > 0
                    and float(preco_promocional) < preco
                ):
                    preco = float(preco_promocional)

            subtotal = preco * quantidade
            total += subtotal
            reservado[id_produto] = quantidade

            linhas_pedido.append(
                {
                    "id_produto": id_produto,
                    "nome_produto": produto["nome_produto"],
                    "quantidade": quantidade,
                    "preco_unitario": preco,
                    "subtotal": subtotal,
                }
            )
                # Combos: o cliente paga o preço do combo; os produtos entram
        # no pedido com preço proporcional e saem do estoque.
        for id_combo, qtd_combo in combos:
            try:
                id_combo = int(id_combo)
                qtd_combo = int(qtd_combo)
            except (TypeError, ValueError):
                raise ValueError("Combo ou quantidade inválidos.")

            if qtd_combo <= 0:
                raise ValueError("A quantidade do combo deve ser maior que zero.")

            combo = conn.execute(
                "SELECT * FROM combos WHERE id_combo = ?", (id_combo,)
            ).fetchone()

            if combo is None or combo["ativo"] != 1:
                raise ValueError(
                    "Um dos combos do carrinho não está mais disponível."
                )

            componentes = conn.execute(
                """
                SELECT p.*, ci.quantidade AS qtd_no_combo
                FROM combo_itens ci
                JOIN produtos p ON p.id_produto = ci.produto_id
                WHERE ci.combo_id = ?
                """,
                (id_combo,),
            ).fetchall()

            if not componentes:
                raise ValueError(f'O combo "{combo["nome"]}" não possui produtos.')

            valor_separado = sum(
                float(c["preco"]) * c["qtd_no_combo"] for c in componentes
            )
            preco_combo = float(combo["preco"])
            fator = preco_combo / valor_separado if valor_separado > 0 else 0

            for c in componentes:
                necessario = c["qtd_no_combo"] * qtd_combo
                ja_reservado = reservado.get(c["id_produto"], 0)

                if c["ativo"] != 1:
                    raise ValueError(f'O combo "{combo["nome"]}" está indisponível.')

                if ja_reservado + necessario > (c["estoque"] or 0):
                    raise ValueError(
                        f'Estoque insuficiente para o combo '
                        f'"{combo["nome"]}" ("{c["nome_produto"]}").'
                    )

                reservado[c["id_produto"]] = ja_reservado + necessario
                preco_item = round(float(c["preco"]) * fator, 2)

                linhas_pedido.append({
                    "id_produto": c["id_produto"],
                    "nome_produto": c["nome_produto"],
                    "quantidade": necessario,
                    "preco_unitario": preco_item,
                    "subtotal": preco_item * necessario,
                })

            total += preco_combo * qtd_combo

        # ----------------------------------------------------
        # 3. Criar o pedido
        # ----------------------------------------------------

        cursor_pedido = conn.execute(
            f"""
            INSERT INTO {T_PEDIDOS}
                (cliente_id, data_pedido, status, valor_total)
            VALUES (?, ?, ?, ?)
            """,
            (
                id_cliente,
                datetime.now().strftime("%d/%m/%Y %H:%M"),
                "Pendente",
                round(total, 2),
            ),
        )

        id_pedido = cursor_pedido.lastrowid

        # ----------------------------------------------------
        # 4. Registrar os itens e atualizar o estoque
        # ----------------------------------------------------

        colunas_itens = _colunas_tabela(conn, T_ITENS)

        obrigatorias_itens = {
            "pedido_id",
            "produto_id",
            "quantidade",
            "preco_unitario",
        }

        if not obrigatorias_itens.issubset(colunas_itens):
            raise RuntimeError(
                "A tabela itens_pedidos não possui todas "
                "as colunas necessárias."
            )

        for item in linhas_pedido:
            if "desconto" in colunas_itens:
                conn.execute(
                    f"""
                    INSERT INTO {T_ITENS}
                        (
                            pedido_id,
                            produto_id,
                            quantidade,
                            preco_unitario,
                            desconto
                        )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        id_pedido,
                        item["id_produto"],
                        item["quantidade"],
                        item["preco_unitario"],
                        0,
                    ),
                )
            else:
                conn.execute(
                    f"""
                    INSERT INTO {T_ITENS}
                        (
                            pedido_id,
                            produto_id,
                            quantidade,
                            preco_unitario
                        )
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        id_pedido,
                        item["id_produto"],
                        item["quantidade"],
                        item["preco_unitario"],
                    ),
                )

            # A condição protege o estoque mesmo se houver alteração
            # inesperada durante a operação.
            cursor_estoque = conn.execute(
                f"""
                UPDATE {T_PRODUTOS}
                SET estoque = estoque - ?
                WHERE id_produto = ?
                  AND estoque >= ?
                """,
                (
                    item["quantidade"],
                    item["id_produto"],
                    item["quantidade"],
                ),
            )

            if cursor_estoque.rowcount != 1:
                raise ValueError(
                    f'O estoque de "{item["nome_produto"]}" '
                    "mudou durante a compra. Tente novamente."
                )

        # Confirma cliente, pedido, itens e estoque de uma só vez.
        conn.commit()

        return id_pedido

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# LISTAR PEDIDOS DE UM CLIENTE
# ============================================================

def listar_pedidos_por_cpf(cpf):
    """Lista os pedidos associados ao CPF informado."""

    conn = _conectar()

    try:
        return conn.execute(
            f"""
            SELECT p.*
            FROM {T_PEDIDOS} p
            JOIN {T_CLIENTES} c
                ON c.id_cliente = p.cliente_id
            WHERE c.cpf = ?
            ORDER BY p.id_pedido DESC
            """,
            (str(cpf).strip(),),
        ).fetchall()

    finally:
        conn.close()


# ============================================================
# BUSCAR UM PEDIDO PERTENCENTE AO CLIENTE
# ============================================================

def buscar_pedido_do_cliente(id_pedido, cpf):
    """
    Retorna o pedido somente se ele pertencer ao CPF informado.
    """

    conn = _conectar()

    try:
        return conn.execute(
            f"""
            SELECT p.*
            FROM {T_PEDIDOS} p
            JOIN {T_CLIENTES} c
                ON c.id_cliente = p.cliente_id
            WHERE p.id_pedido = ?
              AND c.cpf = ?
            """,
            (
                id_pedido,
                str(cpf).strip(),
            ),
        ).fetchone()

    finally:
        conn.close()


# ============================================================
# LISTAR ITENS DO PEDIDO COM NOME DOS PRODUTOS
# ============================================================

def listar_itens_com_nome(id_pedido):
    """Lista os itens do pedido junto com os nomes dos produtos."""

    conn = _conectar()

    try:
        return conn.execute(
            f"""
            SELECT
                i.*,
                pr.nome_produto
            FROM {T_ITENS} i
            LEFT JOIN {T_PRODUTOS} pr
                ON pr.id_produto = i.produto_id
            WHERE i.pedido_id = ?
            ORDER BY i.rowid
            """,
            (id_pedido,),
        ).fetchall()

    finally:
        conn.close()


# ============================================================
# CONTAS DOS CLIENTES: CADASTRO E LOGIN
# ============================================================

T_CONTAS_CLIENTES = "contas_clientes"


def criar_tabela_contas_clientes():
    """Cria a tabela de contas de clientes, se ainda não existir."""

    conn = _conectar()

    try:
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {T_CONTAS_CLIENTES} (
                id_conta INTEGER PRIMARY KEY AUTOINCREMENT,
                cliente_id INTEGER NOT NULL UNIQUE,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                senha_hash TEXT NOT NULL,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (cliente_id)
                    REFERENCES {T_CLIENTES}(id_cliente)
                    ON DELETE CASCADE
            )
            """
        )
        conn.commit()

    finally:
        conn.close()


def buscar_cliente_por_cpf(cpf):
    """Busca um cliente pelo CPF."""

    conn = _conectar()

    try:
        return conn.execute(
            f"""
            SELECT *
            FROM {T_CLIENTES}
            WHERE cpf = ?
            """,
            (str(cpf).strip(),),
        ).fetchone()

    finally:
        conn.close()


def buscar_cliente_por_email(email):
    """Busca uma conta pelo e-mail e retorna os dados do cliente."""

    criar_tabela_contas_clientes()

    conn = _conectar()

    try:
        return conn.execute(
            f"""
            SELECT
                cc.id_conta,
                cc.email,
                cc.senha_hash,
                c.id_cliente,
                c.nome_cliente
            FROM {T_CONTAS_CLIENTES} cc
            JOIN {T_CLIENTES} c
                ON c.id_cliente = cc.cliente_id
            WHERE cc.email = ?
            COLLATE NOCASE
            """,
            (str(email).strip().lower(),),
        ).fetchone()

    finally:
        conn.close()


def adicionar_cliente(nome_cliente, telefone, cpf, cep, endereco):
    """Cadastra os dados pessoais do cliente e retorna seu ID."""

    dados = {
        "nome_cliente": nome_cliente,
        "telefone": telefone,
        "cpf": cpf,
        "cep": cep,
        "endereco": endereco,
    }

    _validar_dados_cliente(dados)

    conn = _conectar()

    try:
        cursor = conn.execute(
            f"""
            INSERT INTO {T_CLIENTES}
                (nome_cliente, telefone, cpf, cep, endereco)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                nome_cliente.strip(),
                telefone.strip(),
                cpf.strip(),
                cep.strip(),
                endereco.strip(),
            ),
        )

        conn.commit()
        return cursor.lastrowid

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


def cadastrar_conta_cliente(cliente_id, email, senha_hash):
    """Associa um e-mail e uma senha criptografada a um cliente."""

    criar_tabela_contas_clientes()

    email = str(email).strip().lower()

    if not email or not senha_hash:
        raise ValueError("E-mail e senha são obrigatórios.")

    conn = _conectar()

    try:
        cursor = conn.execute(
            f"""
            INSERT INTO {T_CONTAS_CLIENTES}
                (cliente_id, email, senha_hash)
            VALUES (?, ?, ?)
            """,
            (cliente_id, email, senha_hash),
        )

        conn.commit()
        return cursor.lastrowid

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()

class CadastroDuplicado(Exception):
    def __init__(self, campo):
        super().__init__(campo)
        self.campo = campo  # "email" ou "cpf"


def cadastrar_cliente_com_conta(nome_cliente, telefone, cpf, cep,
                                endereco, email, senha_hash):
    _validar_dados_cliente({"nome_cliente": nome_cliente, "telefone": telefone,
                            "cpf": cpf, "cep": cep, "endereco": endereco})
    email = str(email).strip().lower()
    criar_tabela_contas_clientes()
    conn = _conectar()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute(f"SELECT 1 FROM {T_CONTAS_CLIENTES} "
                        "WHERE email = ? COLLATE NOCASE", (email,)).fetchone():
            raise CadastroDuplicado("email")

        cliente = conn.execute(f"SELECT id_cliente FROM {T_CLIENTES} WHERE cpf = ?",
                               (cpf.strip(),)).fetchone()
        if cliente:
            id_cliente = cliente["id_cliente"]
            if conn.execute(f"SELECT 1 FROM {T_CONTAS_CLIENTES} WHERE cliente_id = ?",
                            (id_cliente,)).fetchone():
                raise CadastroDuplicado("cpf")
            conn.execute(f"UPDATE {T_CLIENTES} SET nome_cliente=?, telefone=?, "
                         "cep=?, endereco=? WHERE id_cliente=?",
                         (nome_cliente.strip(), telefone.strip(), cep.strip(),
                          endereco.strip(), id_cliente))
        else:
            id_cliente = conn.execute(
                f"INSERT INTO {T_CLIENTES} (nome_cliente, telefone, cpf, cep, endereco) "
                "VALUES (?,?,?,?,?)",
                (nome_cliente.strip(), telefone.strip(), cpf.strip(),
                 cep.strip(), endereco.strip())).lastrowid

        conn.execute(f"INSERT INTO {T_CONTAS_CLIENTES} (cliente_id, email, senha_hash) "
                     "VALUES (?,?,?)", (id_cliente, email, senha_hash))
        conn.commit()
        return id_cliente
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
