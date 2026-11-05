
import os
import sqlite3
from datetime import datetime, timedelta


# ============================================================
# CONFIGURAÇÃO DO BANCO DE DADOS
# ============================================================

DB_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "loja.db"
)

T_PRODUTOS = "produtos"
T_CLIENTES = "clientes"
T_PEDIDOS = "pedido"
T_ITENS = "itens_pedidos"
T_CONTAS_CLIENTES = "contas_clientes"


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
    """Valida os campos obrigatórios do cliente."""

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
            nome_campo = campo.replace("_", " ")
            raise ValueError(
                f"O campo {nome_campo} é obrigatório."
            )


def _normalizar_itens(itens):
    """
    Valida e agrupa produtos repetidos.

    Formato:
        [(id_produto, quantidade), ...]
    """

    if not itens:
        return []

    itens_agrupados = {}

    for item in itens:
        if not isinstance(item, (tuple, list)) or len(item) != 2:
            raise ValueError("Um item do carrinho é inválido.")

        try:
            id_produto = int(item[0])
            quantidade = int(item[1])
        except (TypeError, ValueError):
            raise ValueError("Produto ou quantidade inválidos.")

        if id_produto <= 0:
            raise ValueError("O produto informado é inválido.")

        if quantidade <= 0:
            raise ValueError(
                "A quantidade precisa ser maior que zero."
            )

        itens_agrupados[id_produto] = (
            itens_agrupados.get(id_produto, 0) + quantidade
        )

    return list(itens_agrupados.items())


# ============================================================
# MIGRAÇÃO: ORIGEM DO ITEM (PRODUTO OU COMBO)
# ============================================================

def garantir_colunas_item_combo():
    """
    Adiciona combo_id e combo_nome em itens_pedidos, sem apagar dados.
    Itens antigos ficam com NULL e são mostrados como "Produto".
    """
    conn = _conectar()

    try:
        colunas = _colunas_tabela(conn, T_ITENS)

        if not colunas:
            return

        if "combo_id" not in colunas:
            conn.execute(
                "ALTER TABLE itens_pedidos ADD COLUMN combo_id INTEGER"
            )

        if "combo_nome" not in colunas:
            conn.execute(
                "ALTER TABLE itens_pedidos ADD COLUMN combo_nome TEXT"
            )

        conn.commit()

    finally:
        conn.close()


# ============================================================
# MIGRAÇÃO DOS CAMPOS DE PAGAMENTO
# ============================================================

def garantir_colunas_pagamento():
    """
    Adiciona os campos PIX à tabela pedido sem apagar pedidos antigos.
    Execute depois de criar as tabelas principais do banco.
    """

    conn = _conectar()

    try:
        colunas = _colunas_tabela(conn, T_PEDIDOS)

        if not colunas:
            raise RuntimeError(
                "A tabela 'pedido' não existe. "
                "Inicialize o banco antes da migração."
            )

        novas_colunas = {
            "status_pagamento": """
                ALTER TABLE pedido
                ADD COLUMN status_pagamento TEXT
                NOT NULL DEFAULT 'aguardando_pagamento'
            """,
            "pix_txid": """
                ALTER TABLE pedido
                ADD COLUMN pix_txid TEXT
            """,
            "pix_copia_cola": """
                ALTER TABLE pedido
                ADD COLUMN pix_copia_cola TEXT
            """,
            "pagamento_confirmado_em": """
                ALTER TABLE pedido
                ADD COLUMN pagamento_confirmado_em TEXT
            """,
            "pagamento_expira_em": """
                ALTER TABLE pedido
                ADD COLUMN pagamento_expira_em TEXT
            """,
            "valor_frete": """
                ALTER TABLE pedido
                ADD COLUMN valor_frete REAL NOT NULL DEFAULT 0
            """,
        }

        for nome_coluna, sql in novas_colunas.items():
            if nome_coluna not in colunas:
                conn.execute(sql)

        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_pedido_pix_txid
            ON pedido(pix_txid)
            WHERE pix_txid IS NOT NULL AND pix_txid <> ''
        """)

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# FINALIZAR COMPRA
# ============================================================

def finalizar_compra(dados, itens, combos=None, valor_frete=0.0):
    """
    Cria o pedido, atualiza os dados do cliente, registra os itens
    e desconta o estoque dentro de uma única transação.

    Parâmetros:
        dados: nome_cliente, telefone, cpf, cep e endereco.
        itens: lista de (id_produto, quantidade).
        combos: lista opcional de (id_combo, quantidade).
        valor_frete: frete somado ao total do pedido.

    Retorna:
        ID do pedido criado.

    O pedido começa aguardando pagamento, desde que a migração
    de pagamento tenha sido executada.
    """

    if not isinstance(dados, dict):
        raise ValueError("Os dados do cliente são inválidos.")

    try:
        valor_frete = round(max(float(valor_frete or 0), 0.0), 2)
    except (TypeError, ValueError):
        valor_frete = 0.0

    _validar_dados_cliente(dados)

    itens_normalizados = _normalizar_itens(itens)
    combos = combos or []

    if not itens_normalizados and not combos:
        raise ValueError("O carrinho está vazio.")

    garantir_colunas_item_combo()

    conn = _conectar()

    try:
        conn.execute("BEGIN IMMEDIATE")

        colunas_produtos = _colunas_tabela(conn, T_PRODUTOS)
        colunas_clientes = _colunas_tabela(conn, T_CLIENTES)
        colunas_pedidos = _colunas_tabela(conn, T_PEDIDOS)
        colunas_itens = _colunas_tabela(conn, T_ITENS)

        obrigatorias_produtos = {
            "id_produto",
            "nome_produto",
            "preco",
            "estoque",
        }

        if not obrigatorias_produtos.issubset(colunas_produtos):
            raise RuntimeError(
                "A tabela produtos não possui todas as colunas necessárias."
            )

        obrigatorias_clientes = {
            "id_cliente",
            "nome_cliente",
            "cpf",
            "telefone",
            "cep",
            "endereco",
        }

        if not obrigatorias_clientes.issubset(colunas_clientes):
            raise RuntimeError(
                "A tabela clientes não possui todas as colunas necessárias."
            )

        obrigatorias_pedidos = {
            "id_pedido",
            "cliente_id",
            "data_pedido",
            "status",
            "valor_total",
        }

        if not obrigatorias_pedidos.issubset(colunas_pedidos):
            raise RuntimeError(
                "A tabela pedido não possui todas as colunas necessárias."
            )

        obrigatorias_itens = {
            "pedido_id",
            "produto_id",
            "quantidade",
            "preco_unitario",
        }

        if not obrigatorias_itens.issubset(colunas_itens):
            raise RuntimeError(
                "A tabela itens_pedidos não possui todas as colunas necessárias."
            )

        # ----------------------------------------------------
        # 1. LOCALIZAR OU CADASTRAR O CLIENTE
        # ----------------------------------------------------

        cpf = str(dados["cpf"]).strip()
        nome_cliente = str(dados["nome_cliente"]).strip()
        telefone = str(dados["telefone"]).strip()
        cep = str(dados["cep"]).strip()
        endereco = str(dados["endereco"]).strip()

        cliente = conn.execute("""
            SELECT id_cliente
            FROM clientes
            WHERE cpf = ?
        """, (cpf,)).fetchone()

        if cliente:
            id_cliente = cliente["id_cliente"]

            conn.execute("""
                UPDATE clientes
                SET nome_cliente = ?,
                    telefone = ?,
                    cep = ?,
                    endereco = ?
                WHERE id_cliente = ?
            """, (
                nome_cliente,
                telefone,
                cep,
                endereco,
                id_cliente,
            ))

        else:
            cursor_cliente = conn.execute("""
                INSERT INTO clientes (
                    nome_cliente,
                    telefone,
                    cpf,
                    cep,
                    endereco
                )
                VALUES (?, ?, ?, ?, ?)
            """, (
                nome_cliente,
                telefone,
                cpf,
                cep,
                endereco,
            ))

            id_cliente = cursor_cliente.lastrowid

        # ----------------------------------------------------
        # 2. VALIDAR PRODUTOS E PREÇOS
        # ----------------------------------------------------

        linhas_pedido = []
        total = 0.0

        # Soma toda a quantidade necessária de cada produto,
        # incluindo produtos individuais e produtos de combos.
        reservado = {}

        for id_produto, quantidade in itens_normalizados:
            produto = conn.execute("""
                SELECT *
                FROM produtos
                WHERE id_produto = ?
            """, (id_produto,)).fetchone()

            if produto is None:
                raise ValueError(
                    "Um dos produtos do carrinho não existe mais."
                )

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

            if "preco_promocional" in colunas_produtos:
                preco_promocional = produto["preco_promocional"]

                if (
                    preco_promocional is not None
                    and float(preco_promocional) > 0
                    and float(preco_promocional) < preco
                ):
                    preco = float(preco_promocional)

            subtotal = round(preco * quantidade, 2)
            total += subtotal

            reservado[id_produto] = (
                reservado.get(id_produto, 0) + quantidade
            )

            linhas_pedido.append({
                "id_produto": id_produto,
                "nome_produto": produto["nome_produto"],
                "quantidade": quantidade,
                "preco_unitario": preco,
                "subtotal": subtotal,
            })

        # ----------------------------------------------------
        # 3. VALIDAR COMBOS E SEUS COMPONENTES
        # ----------------------------------------------------

        for item_combo in combos:
            if (
                not isinstance(item_combo, (tuple, list))
                or len(item_combo) != 2
            ):
                raise ValueError("Um combo do carrinho é inválido.")

            try:
                id_combo = int(item_combo[0])
                qtd_combo = int(item_combo[1])
            except (TypeError, ValueError):
                raise ValueError("Combo ou quantidade inválidos.")

            if id_combo <= 0 or qtd_combo <= 0:
                raise ValueError(
                    "O combo e sua quantidade precisam ser válidos."
                )

            combo = conn.execute("""
                SELECT *
                FROM combos
                WHERE id_combo = ?
            """, (id_combo,)).fetchone()

            if combo is None or combo["ativo"] != 1:
                raise ValueError(
                    "Um dos combos do carrinho está indisponível."
                )

            componentes = conn.execute("""
                SELECT
                    p.*,
                    ci.quantidade AS qtd_no_combo
                FROM combo_itens ci
                JOIN produtos p
                    ON p.id_produto = ci.produto_id
                WHERE ci.combo_id = ?
            """, (id_combo,)).fetchall()

            if not componentes:
                raise ValueError(
                    f'O combo "{combo["nome"]}" não possui produtos.'
                )

            valor_separado = sum(
                float(c["preco"]) * int(c["qtd_no_combo"])
                for c in componentes
            )

            preco_combo = float(combo["preco"])

            if preco_combo < 0:
                raise ValueError("O preço de um combo é inválido.")

            fator = (
                preco_combo / valor_separado
                if valor_separado > 0
                else 0
            )

            for componente in componentes:
                if componente["ativo"] != 1:
                    raise ValueError(
                        f'O produto "{componente["nome_produto"]}" '
                        f'do combo "{combo["nome"]}" está indisponível.'
                    )

                necessario = (
                    int(componente["qtd_no_combo"]) * qtd_combo
                )

                id_componente = componente["id_produto"]

                reservado[id_componente] = (
                    reservado.get(id_componente, 0) + necessario
                )

                if reservado[id_componente] > (
                    componente["estoque"] or 0
                ):
                    raise ValueError(
                        f'Estoque insuficiente para o combo '
                        f'"{combo["nome"]}", produto '
                        f'"{componente["nome_produto"]}".'
                    )

                preco_item = round(
                    float(componente["preco"]) * fator,
                    2
                )

                linhas_pedido.append({
                    "id_produto": id_componente,
                    "nome_produto": componente["nome_produto"],
                    "quantidade": necessario,
                    "preco_unitario": preco_item,
                    "subtotal": round(
                        preco_item * necessario, 2
                    ),
                    "combo_id": id_combo,
                    "combo_nome": combo["nome"],
                })

            total += preco_combo * qtd_combo

        total = round(total + valor_frete, 2)

        # Verificação final: soma todas as quantidades por produto
        # e compara com o estoque disponível.
        for id_produto, quantidade_total in reservado.items():
            produto = conn.execute("""
                SELECT nome_produto, estoque
                FROM produtos
                WHERE id_produto = ?
            """, (id_produto,)).fetchone()

            if (
                produto is None
                or produto["estoque"] is None
                or quantidade_total > produto["estoque"]
            ):
                nome = (
                    produto["nome_produto"]
                    if produto else str(id_produto)
                )
                disponivel = (
                    produto["estoque"] or 0
                    if produto else 0
                )

                raise ValueError(
                    f'Estoque insuficiente para "{nome}". '
                    f"Disponível: {disponivel}."
                )

        # ----------------------------------------------------
        # 4. CRIAR O PEDIDO
        # ----------------------------------------------------

        colunas_pedido = [
            "cliente_id",
            "data_pedido",
            "status",
            "valor_total",
        ]

        valores_pedido = [
            id_cliente,
            datetime.now().strftime("%d/%m/%Y %H:%M"),
            "Pendente",
            total,
        ]

        if "status_pagamento" in colunas_pedidos:
            colunas_pedido.append("status_pagamento")
            valores_pedido.append("aguardando_pagamento")

        if "valor_frete" in colunas_pedidos:
            colunas_pedido.append("valor_frete")
            valores_pedido.append(valor_frete)

        placeholders = ", ".join("?" for _ in colunas_pedido)
        nomes_colunas = ", ".join(colunas_pedido)

        cursor_pedido = conn.execute(
            f"""
            INSERT INTO pedido ({nomes_colunas})
            VALUES ({placeholders})
            """,
            valores_pedido,
        )

        id_pedido = cursor_pedido.lastrowid

        # ----------------------------------------------------
        # 5. REGISTRAR OS ITENS DO PEDIDO
        # ----------------------------------------------------

        for item in linhas_pedido:
            colunas_item = [
                "pedido_id",
                "produto_id",
                "quantidade",
                "preco_unitario",
            ]
            valores_item = [
                id_pedido,
                item["id_produto"],
                item["quantidade"],
                item["preco_unitario"],
            ]

            if "desconto" in colunas_itens:
                colunas_item.append("desconto")
                valores_item.append(0)

            if "combo_id" in colunas_itens:
                colunas_item.append("combo_id")
                valores_item.append(item.get("combo_id"))

            if "combo_nome" in colunas_itens:
                colunas_item.append("combo_nome")
                valores_item.append(item.get("combo_nome"))

            conn.execute(
                f"""
                INSERT INTO itens_pedidos ({", ".join(colunas_item)})
                VALUES ({", ".join("?" for _ in colunas_item)})
                """,
                valores_item,
            )

        # ----------------------------------------------------
        # 6. DESCONTAR ESTOQUE UMA VEZ POR PRODUTO
        # ----------------------------------------------------

        for id_produto, quantidade_total in reservado.items():
            cursor_estoque = conn.execute("""
                UPDATE produtos
                SET estoque = estoque - ?
                WHERE id_produto = ?
                  AND estoque >= ?
            """, (
                quantidade_total,
                id_produto,
                quantidade_total,
            ))

            if cursor_estoque.rowcount != 1:
                raise ValueError(
                    "O estoque mudou durante a compra. "
                    "Atualize o carrinho e tente novamente."
                )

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
    conn = _conectar()

    try:
        return conn.execute("""
            SELECT p.*
            FROM pedido p
            JOIN clientes c
                ON c.id_cliente = p.cliente_id
            WHERE c.cpf = ?
            ORDER BY p.id_pedido DESC
        """, (str(cpf).strip(),)).fetchall()

    finally:
        conn.close()


# ============================================================
# BUSCAR PEDIDO PERTENCENTE AO CLIENTE
# ============================================================

def buscar_pedido_do_cliente(id_pedido, cpf):
    conn = _conectar()

    try:
        return conn.execute("""
            SELECT p.*
            FROM pedido p
            JOIN clientes c
                ON c.id_cliente = p.cliente_id
            WHERE p.id_pedido = ?
              AND c.cpf = ?
        """, (
            id_pedido,
            str(cpf).strip(),
        )).fetchone()

    finally:
        conn.close()


# ============================================================
# LISTAR ITENS DO PEDIDO
# ============================================================

def listar_itens_com_nome(id_pedido):
    conn = _conectar()

    try:
        return conn.execute("""
            SELECT
                i.*,
                pr.nome_produto
            FROM itens_pedidos i
            LEFT JOIN produtos pr
                ON pr.id_produto = i.produto_id
            WHERE i.pedido_id = ?
            ORDER BY i.rowid
        """, (id_pedido,)).fetchall()

    finally:
        conn.close()


# ============================================================
# TABELA DE CONTAS DE CLIENTES
# ============================================================

def criar_tabela_contas_clientes():
    conn = _conectar()

    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS contas_clientes (
                id_conta INTEGER PRIMARY KEY AUTOINCREMENT,
                cliente_id INTEGER NOT NULL UNIQUE,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                senha_hash TEXT NOT NULL,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (cliente_id)
                    REFERENCES clientes(id_cliente)
                    ON DELETE CASCADE
            )
        """)

        conn.commit()

    finally:
        conn.close()


# ============================================================
# BUSCAR CLIENTE POR CPF
# ============================================================

def buscar_cliente_por_cpf(cpf):
    conn = _conectar()

    try:
        return conn.execute("""
            SELECT *
            FROM clientes
            WHERE cpf = ?
        """, (str(cpf).strip(),)).fetchone()

    finally:
        conn.close()


# ============================================================
# BUSCAR CLIENTE POR E-MAIL
# ============================================================

def buscar_cliente_por_email(email):
    criar_tabela_contas_clientes()

    conn = _conectar()

    try:
        return conn.execute("""
            SELECT
                cc.id_conta,
                cc.email,
                cc.senha_hash,
                c.id_cliente,
                c.nome_cliente
            FROM contas_clientes cc
            JOIN clientes c
                ON c.id_cliente = cc.cliente_id
            WHERE cc.email = ? COLLATE NOCASE
        """, (str(email).strip().lower(),)).fetchone()

    finally:
        conn.close()


# ============================================================
# ADICIONAR CLIENTE
# ============================================================

def adicionar_cliente(
    nome_cliente,
    telefone,
    cpf,
    cep,
    endereco
):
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
        cursor = conn.execute("""
            INSERT INTO clientes (
                nome_cliente,
                telefone,
                cpf,
                cep,
                endereco
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            nome_cliente.strip(),
            telefone.strip(),
            cpf.strip(),
            cep.strip(),
            endereco.strip(),
        ))

        conn.commit()
        return cursor.lastrowid

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# CADASTRAR CONTA DE CLIENTE
# ============================================================

def cadastrar_conta_cliente(cliente_id, email, senha_hash):
    criar_tabela_contas_clientes()

    email = str(email).strip().lower()

    if not email or not senha_hash:
        raise ValueError("E-mail e senha são obrigatórios.")

    conn = _conectar()

    try:
        cursor = conn.execute("""
            INSERT INTO contas_clientes (
                cliente_id,
                email,
                senha_hash
            )
            VALUES (?, ?, ?)
        """, (cliente_id, email, senha_hash))

        conn.commit()
        return cursor.lastrowid

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# EXCEÇÃO PARA CADASTRO DUPLICADO
# ============================================================

class CadastroDuplicado(Exception):
    def __init__(self, campo):
        super().__init__(campo)
        self.campo = campo


# ============================================================
# CADASTRAR CLIENTE COM CONTA
# ============================================================

def cadastrar_cliente_com_conta(
    nome_cliente,
    telefone,
    cpf,
    cep,
    endereco,
    email,
    senha_hash
):
    dados = {
        "nome_cliente": nome_cliente,
        "telefone": telefone,
        "cpf": cpf,
        "cep": cep,
        "endereco": endereco,
    }

    _validar_dados_cliente(dados)

    email = str(email).strip().lower()

    if not email or not senha_hash:
        raise ValueError("E-mail e senha são obrigatórios.")

    criar_tabela_contas_clientes()

    conn = _conectar()

    try:
        conn.execute("BEGIN IMMEDIATE")

        conta_existente = conn.execute("""
            SELECT 1
            FROM contas_clientes
            WHERE email = ? COLLATE NOCASE
        """, (email,)).fetchone()

        if conta_existente:
            raise CadastroDuplicado("email")

        cliente = conn.execute("""
            SELECT id_cliente
            FROM clientes
            WHERE cpf = ?
        """, (cpf.strip(),)).fetchone()

        if cliente:
            id_cliente = cliente["id_cliente"]

            conta_cliente = conn.execute("""
                SELECT 1
                FROM contas_clientes
                WHERE cliente_id = ?
            """, (id_cliente,)).fetchone()

            if conta_cliente:
                raise CadastroDuplicado("cpf")

            conn.execute("""
                UPDATE clientes
                SET nome_cliente = ?,
                    telefone = ?,
                    cep = ?,
                    endereco = ?
                WHERE id_cliente = ?
            """, (
                nome_cliente.strip(),
                telefone.strip(),
                cep.strip(),
                endereco.strip(),
                id_cliente,
            ))

        else:
            cursor_cliente = conn.execute("""
                INSERT INTO clientes (
                    nome_cliente,
                    telefone,
                    cpf,
                    cep,
                    endereco
                )
                VALUES (?, ?, ?, ?, ?)
            """, (
                nome_cliente.strip(),
                telefone.strip(),
                cpf.strip(),
                cep.strip(),
                endereco.strip(),
            ))

            id_cliente = cursor_cliente.lastrowid

        conn.execute("""
            INSERT INTO contas_clientes (
                cliente_id,
                email,
                senha_hash
            )
            VALUES (?, ?, ?)
        """, (id_cliente, email, senha_hash))

        conn.commit()
        return id_cliente

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# REGISTRAR DADOS DO PIX
# ============================================================

def registrar_dados_pix(id_pedido, pix_copia_cola, txid=None):
    """
    Registra um código PIX válido fornecido pela instituição
    financeira ou por um provedor de pagamentos.

    Não cria nem valida um pagamento bancário por conta própria.
    """

    if (
        not pix_copia_cola
        or not str(pix_copia_cola).strip()
    ):
        raise ValueError("O código PIX é obrigatório.")

    pix_copia_cola = str(pix_copia_cola).strip()

    if txid is not None:
        txid = str(txid).strip() or None

    garantir_colunas_pagamento()

    agora = datetime.now()
    expiracao = agora + timedelta(minutes=30)

    conn = _conectar()

    try:
        conn.execute("BEGIN IMMEDIATE")

        pedido = conn.execute("""
            SELECT id_pedido, status_pagamento
            FROM pedido
            WHERE id_pedido = ?
        """, (id_pedido,)).fetchone()

        if pedido is None:
            raise ValueError("Pedido não encontrado.")

        if pedido["status_pagamento"] == "pago":
            raise ValueError("Este pedido já foi pago.")

        if pedido["status_pagamento"] == "expirado":
            raise ValueError(
                "Este pedido expirou. Gere um novo pedido."
            )

        conn.execute("""
            UPDATE pedido
            SET pix_copia_cola = ?,
                pix_txid = ?,
                status_pagamento = 'aguardando_pagamento',
                pagamento_expira_em = ?
            WHERE id_pedido = ?
        """, (
            pix_copia_cola,
            txid,
            expiracao.isoformat(timespec="seconds"),
            id_pedido,
        ))

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# BUSCAR PEDIDO PARA EXIBIR PAGAMENTO
# ============================================================

def buscar_pedido_pagamento(id_pedido):
    garantir_colunas_pagamento()

    conn = _conectar()

    try:
        return conn.execute("""
            SELECT
                id_pedido,
                valor_total,
                status,
                status_pagamento,
                pix_txid,
                pix_copia_cola,
                pagamento_confirmado_em,
                pagamento_expira_em
            FROM pedido
            WHERE id_pedido = ?
        """, (id_pedido,)).fetchone()

    finally:
        conn.close()


# ============================================================
# ATUALIZAR EXPIRAÇÃO DO PIX
# ============================================================

def atualizar_expiracao_pagamento(id_pedido):
    """Expira um pagamento pendente após o prazo configurado."""

    conn = _conectar()

    try:
        conn.execute("BEGIN IMMEDIATE")

        pedido = conn.execute("""
            SELECT status_pagamento, pagamento_expira_em
            FROM pedido
            WHERE id_pedido = ?
        """, (id_pedido,)).fetchone()

        if pedido is None:
            raise ValueError("Pedido não encontrado.")

        expirou = False

        if (
            pedido["status_pagamento"] == "aguardando_pagamento"
            and pedido["pagamento_expira_em"]
        ):
            expiracao = datetime.fromisoformat(
                pedido["pagamento_expira_em"]
            )

            if datetime.now() >= expiracao:
                cursor = conn.execute("""
                    UPDATE pedido
                    SET status_pagamento = 'expirado'
                    WHERE id_pedido = ?
                      AND status_pagamento = 'aguardando_pagamento'
                """, (id_pedido,))

                expirou = cursor.rowcount == 1

        conn.commit()
        return expirou

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# CONFIRMAR PAGAMENTO MANUALMENTE
# ============================================================

def confirmar_pagamento_manual(id_pedido):
    """
    Marca o pagamento como pago.

    ATENÇÃO:
    Chame somente a partir de uma rota administrativa protegida
    e depois de verificar o recebimento real no extrato bancário.
    Esta função não consulta o banco nem verifica transferências.
    """

    conn = _conectar()

    try:
        conn.execute("BEGIN IMMEDIATE")

        pedido = conn.execute("""
            SELECT
                status_pagamento,
                pagamento_expira_em
            FROM pedido
            WHERE id_pedido = ?
        """, (id_pedido,)).fetchone()

        if pedido is None:
            raise ValueError("Pedido não encontrado.")

        if pedido["status_pagamento"] == "pago":
            conn.commit()
            return False

        if pedido["status_pagamento"] != "aguardando_pagamento":
            raise ValueError(
                "O pedido não está aguardando pagamento."
            )

        if pedido["pagamento_expira_em"]:
            expiracao = datetime.fromisoformat(
                pedido["pagamento_expira_em"]
            )

            if datetime.now() >= expiracao:
                conn.execute("""
                    UPDATE pedido
                    SET status_pagamento = 'expirado'
                    WHERE id_pedido = ?
                      AND status_pagamento = 'aguardando_pagamento'
                """, (id_pedido,))

                conn.commit()

                raise ValueError(
                    "O prazo do pagamento expirou."
                )

        agora = datetime.now().isoformat(timespec="seconds")

        cursor = conn.execute("""
            UPDATE pedido
            SET status_pagamento = 'pago',
                pagamento_confirmado_em = ?
            WHERE id_pedido = ?
              AND status_pagamento = 'aguardando_pagamento'
        """, (agora, id_pedido))

        if cursor.rowcount != 1:
            raise ValueError(
                "Não foi possível confirmar o pagamento."
            )

        conn.commit()
        return True

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# INICIALIZAÇÃO E CONTA DO CLIENTE
# ============================================================

def criar_banco():
    """
    As tabelas principais são criadas por banco.criar_banco().
    Aqui garantimos apenas a tabela de contas dos clientes.
    """
    criar_tabela_contas_clientes()


def buscar_conta_cliente_por_id(id_cliente):
    conn = _conectar()

    try:
        return conn.execute(
            f"""
            SELECT *
            FROM {T_CONTAS_CLIENTES}
            WHERE cliente_id = ?
            """,
            (id_cliente,),
        ).fetchone()

    finally:
        conn.close()


def atualizar_senha_cliente(id_cliente, senha_hash):
    conn = _conectar()

    try:
        cursor = conn.execute(
            f"""
            UPDATE {T_CONTAS_CLIENTES}
            SET senha_hash = ?
            WHERE cliente_id = ?
            """,
            (senha_hash, id_cliente),
        )
        conn.commit()
        return cursor.rowcount > 0

    finally:
        conn.close()


# ============================================================
# CONFIRMAÇÃO MANUAL DO PAGAMENTO PIX
# ============================================================

STATUS_AGUARDANDO = "Aguardando confirmação"


def informar_pagamento(id_pedido):
    """O cliente avisa que pagou. Só vale para pedidos Pendentes."""
    conn = _conectar()

    try:
        cursor = conn.execute(
            """
            UPDATE pedido
            SET status = ?
            WHERE id_pedido = ? AND status = 'Pendente'
            """,
            (STATUS_AGUARDANDO, id_pedido),
        )
        conn.commit()
        return cursor.rowcount > 0

    finally:
        conn.close()


def confirmar_pagamento_admin(id_pedido):
    """
    O administrador confirma o recebimento (depois de conferir o extrato).
    Retorna True se mudou o pedido para Pago.
    """
    conn = _conectar()

    try:
        colunas = _colunas_tabela(conn, T_PEDIDOS)
        agora = datetime.now().isoformat(timespec="seconds")

        extras = ""
        parametros = ["Pago"]

        if "status_pagamento" in colunas:
            extras += ", status_pagamento = 'pago'"
        if "pagamento_confirmado_em" in colunas:
            extras += ", pagamento_confirmado_em = ?"
            parametros.append(agora)

        parametros.append(id_pedido)

        cursor = conn.execute(
            f"""
            UPDATE pedido
            SET status = ?{extras}
            WHERE id_pedido = ?
              AND status IN ('Pendente', '{STATUS_AGUARDANDO}')
            """,
            parametros,
        )
        conn.commit()
        return cursor.rowcount > 0

    finally:
        conn.close()

