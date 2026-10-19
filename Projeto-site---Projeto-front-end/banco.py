
import sqlite3
from contextlib import contextmanager

NOME_BANCO = "loja.db"


# ==================================================
# CONEXAO COM O BANCO DE DADOS
# ==================================================

def conectar():
    banco = sqlite3.connect(
        NOME_BANCO,
        timeout=10
    )

    banco.row_factory = sqlite3.Row
    banco.execute("PRAGMA foreign_keys = ON")

    return banco


@contextmanager
def conexao_segura():
    banco = conectar()

    try:
        yield banco
        banco.commit()

    except Exception:
        banco.rollback()
        raise

    finally:
        banco.close()


# ==================================================
# CRIAR AS TABELAS
# ==================================================

def criar_banco():
    with conexao_segura() as banco:
        banco.executescript("""
            CREATE TABLE IF NOT EXISTS produtos (
                id_produto INTEGER PRIMARY KEY AUTOINCREMENT,
                nome_produto TEXT NOT NULL,
                descricao TEXT,
                preco REAL NOT NULL,
                estoque INTEGER NOT NULL,
                imagem TEXT,
                ativo INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS clientes (
                id_cliente INTEGER PRIMARY KEY AUTOINCREMENT,
                nome_cliente TEXT NOT NULL,
                cpf TEXT NOT NULL UNIQUE,
                telefone TEXT NOT NULL,
                endereco TEXT NOT NULL,
                cep TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS pedido (
                id_pedido INTEGER PRIMARY KEY AUTOINCREMENT,
                cliente_id INTEGER NOT NULL,
                data_pedido TEXT NOT NULL,
                status TEXT NOT NULL,
                valor_total REAL NOT NULL,
                FOREIGN KEY (cliente_id)
                    REFERENCES clientes (id_cliente)
            );

            CREATE TABLE IF NOT EXISTS itens_pedidos (
                id_item INTEGER PRIMARY KEY AUTOINCREMENT,
                pedido_id INTEGER NOT NULL,
                produto_id INTEGER NOT NULL,
                quantidade INTEGER NOT NULL,
                preco_unitario REAL NOT NULL,
                desconto REAL NOT NULL,
                FOREIGN KEY (pedido_id)
                    REFERENCES pedido (id_pedido),
                FOREIGN KEY (produto_id)
                    REFERENCES produtos (id_produto)
            );
        """)

        # Verifica as colunas existentes na tabela produtos.
        colunas = banco.execute(
            "PRAGMA table_info(produtos)"
        ).fetchall()

        nomes_colunas = [
            coluna["name"] for coluna in colunas
        ]

        # Adiciona a coluna imagem em bancos antigos.
        if "imagem" not in nomes_colunas:
            banco.execute("""
                ALTER TABLE produtos
                ADD COLUMN imagem TEXT
            """)

        # Adiciona a coluna ativo em bancos antigos.
        if "ativo" not in nomes_colunas:
            banco.execute("""
                ALTER TABLE produtos
                ADD COLUMN ativo INTEGER NOT NULL DEFAULT 1
            """)


# ==================================================
# PRODUTOS
# ==================================================

def listar_produtos():
    with conexao_segura() as banco:
        produtos = banco.execute("""
            SELECT *
            FROM produtos
            ORDER BY id_produto DESC
        """).fetchall()

    return produtos


def listar_produtos_ativos():
    with conexao_segura() as banco:
        produtos = banco.execute("""
            SELECT *
            FROM produtos
            WHERE ativo = 1
            ORDER BY id_produto DESC
        """).fetchall()

    return produtos


def buscar_produto(id_produto):
    with conexao_segura() as banco:
        produto = banco.execute("""
            SELECT *
            FROM produtos
            WHERE id_produto = ?
        """, (id_produto,)).fetchone()

    return produto


def adicionar_produto(
    nome_produto, descricao, preco, estoque, imagem
):
    with conexao_segura() as banco:
        banco.execute("""
            INSERT INTO produtos (
                nome_produto,
                descricao,
                preco,
                estoque,
                imagem,
                ativo
            )
            VALUES (?, ?, ?, ?, ?, 1)
        """, (
            nome_produto,
            descricao,
            preco,
            estoque,
            imagem
        ))


def atualizar_produto(
    id_produto,
    nome_produto,
    descricao,
    preco,
    estoque,
    imagem
):
    with conexao_segura() as banco:
        banco.execute("""
            UPDATE produtos
            SET nome_produto = ?,
                descricao = ?,
                preco = ?,
                estoque = ?,
                imagem = ?
            WHERE id_produto = ?
        """, (
            nome_produto,
            descricao,
            preco,
            estoque,
            imagem,
            id_produto
        ))


def atualizar_status_produto(id_produto, novo_status):
    if novo_status not in (0, 1):
        raise ValueError("Status do produto inválido.")

    with conexao_segura() as banco:
        banco.execute("""
            UPDATE produtos
            SET ativo = ?
            WHERE id_produto = ?
        """, (
            novo_status,
            id_produto
        ))


def excluir_produto(id_produto):
    with conexao_segura() as banco:
        banco.execute("""
            DELETE FROM produtos
            WHERE id_produto = ?
        """, (id_produto,))


# ==================================================
# CLIENTES
# ==================================================

def listar_clientes():
    with conexao_segura() as banco:
        clientes = banco.execute("""
            SELECT *
            FROM clientes
            ORDER BY id_cliente DESC
        """).fetchall()

    return clientes


def adicionar_cliente(
    nome_cliente, telefone, cpf, cep, endereco
):
    with conexao_segura() as banco:
        banco.execute("""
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
            endereco
        ))


def atualizar_cliente(
    id_cliente,
    nome_cliente,
    telefone,
    cpf,
    cep,
    endereco
):
    with conexao_segura() as banco:
        banco.execute("""
            UPDATE clientes
            SET nome_cliente = ?,
                telefone = ?,
                cpf = ?,
                cep = ?,
                endereco = ?
            WHERE id_cliente = ?
        """, (
            nome_cliente,
            telefone,
            cpf,
            cep,
            endereco,
            id_cliente
        ))


def buscar_cliente(id_cliente):
    with conexao_segura() as banco:
        cliente = banco.execute("""
            SELECT *
            FROM clientes
            WHERE id_cliente = ?
        """, (id_cliente,)).fetchone()

    return cliente


def excluir_cliente(id_cliente):
    with conexao_segura() as banco:
        banco.execute("""
            DELETE FROM clientes
            WHERE id_cliente = ?
        """, (id_cliente,))


# ==================================================
# PEDIDOS
# ==================================================

def listar_pedido():
    with conexao_segura() as banco:
        pedidos = banco.execute("""
            SELECT *
            FROM pedido
            ORDER BY id_pedido DESC
        """).fetchall()

    return pedidos


def adicionar_pedido(
    cliente_id, data_pedido, status, valor_total
):
    with conexao_segura() as banco:
        banco.execute("""
            INSERT INTO pedido (
                cliente_id,
                data_pedido,
                status,
                valor_total
            )
            VALUES (?, ?, ?, ?)
        """, (
            cliente_id,
            data_pedido,
            status,
            valor_total
        ))


def atualizar_pedido(
    cliente_id,
    data_pedido,
    status,
    valor_total,
    id_pedido
):
    with conexao_segura() as banco:
        banco.execute("""
            UPDATE pedido
            SET cliente_id = ?,
                data_pedido = ?,
                status = ?,
                valor_total = ?
            WHERE id_pedido = ?
        """, (
            cliente_id,
            data_pedido,
            status,
            valor_total,
            id_pedido
        ))


def buscar_pedido(id_pedido):
    with conexao_segura() as banco:
        pedido = banco.execute("""
            SELECT *
            FROM pedido
            WHERE id_pedido = ?
        """, (id_pedido,)).fetchone()

    return pedido


def atualizar_pedido_status(id_pedido, novo_status):
    with conexao_segura() as banco:
        banco.execute("""
            UPDATE pedido
            SET status = ?
            WHERE id_pedido = ?
        """, (
            novo_status,
            id_pedido
        ))


def excluir_pedido(id_pedido):
    with conexao_segura() as banco:
        banco.execute("""
            DELETE FROM pedido
            WHERE id_pedido = ?
        """, (id_pedido,))


# ==================================================
# ITENS DOS PEDIDOS
# ==================================================

def listar_itens_pedidos(id_pedido):
    with conexao_segura() as banco:
        itens = banco.execute("""
            SELECT *
            FROM itens_pedidos
            WHERE pedido_id = ?
            ORDER BY id_item DESC
        """, (id_pedido,)).fetchall()

    return itens


def adicionar_item_pedido(
    pedido_id,
    produto_id,
    quantidade,
    preco_unitario,
    desconto
):
    with conexao_segura() as banco:
        banco.execute("""
            INSERT INTO itens_pedidos (
                pedido_id,
                produto_id,
                quantidade,
                preco_unitario,
                desconto
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            pedido_id,
            produto_id,
            quantidade,
            preco_unitario,
            desconto
        ))


def atualizar_item_pedido(
    id_item,
    pedido_id,
    produto_id,
    quantidade,
    preco_unitario,
    desconto
):
    with conexao_segura() as banco:
        banco.execute("""
            UPDATE itens_pedidos
            SET pedido_id = ?,
                produto_id = ?,
                quantidade = ?,
                preco_unitario = ?,
                desconto = ?
            WHERE id_item = ?
        """, (
            pedido_id,
            produto_id,
            quantidade,
            preco_unitario,
            desconto,
            id_item
        ))


def buscar_item_pedido(id_item):
    with conexao_segura() as banco:
        item = banco.execute("""
            SELECT *
            FROM itens_pedidos
            WHERE id_item = ?
        """, (id_item,)).fetchone()

    return item


def excluir_item_pedido(id_item):
    with conexao_segura() as banco:
        banco.execute("""
            DELETE FROM itens_pedidos
            WHERE id_item = ?
        """, (id_item,))
