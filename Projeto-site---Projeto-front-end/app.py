
from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session
)

import banco
import banco_loja
import os
import uuid
import sqlite3



from functools import wraps
from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)

from flask_wtf.csrf import CSRFProtect
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from datetime import timedelta

from werkzeug.utils import secure_filename

from validacoes import (
    validar_nomeCliente,
    validar_nomeProduto,
    validar_telefone,
    validar_cep,
    validar_endereco,
    validar_preco,
    validar_estoque,
    validar_cpf,
    validar_email,
    validar_senha
)

from dotenv import load_dotenv
load_dotenv()


# =========================================================
# CONFIGURAÇÃO DO FLASK
# =========================================================

app = Flask(__name__)

CHAVE_SECRETA = os.environ.get("FLASK_SECRET_KEY")

if not CHAVE_SECRETA:
    raise RuntimeError(
        "Configure a variável de ambiente FLASK_SECRET_KEY "
        "antes de iniciar a aplicação."
    )

app.config.update(
    SECRET_KEY=CHAVE_SECRETA,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=(
        os.environ.get("FLASK_ENVIRONMENT") == "production"
    ),
    PERMANENT_SESSION_LIFETIME=timedelta(minutes=30)
)

csrf = CSRFProtect(app)

limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri=os.environ.get(
        "RATELIMIT_STORAGE_URI",
        "memory://"
    )
)

limiter.init_app(app)

PASTA_IMAGENS = os.path.join(
    app.static_folder,
    "imagens"
)

os.makedirs(PASTA_IMAGENS, exist_ok=True)

EXTENSOES_PERMITIDAS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp"
}

CAMINHO_BANCO = os.path.join(
    app.root_path,
    "loja.db"
)


# =========================================================
# CONFIGURAÇÕES DISPONÍVEIS NOS TEMPLATES
# =========================================================

@app.context_processor
def disponibilizar_configuracoes_loja():
    """
    Disponibiliza as configurações da loja em todos os templates.
    """

    try:
        config = banco.obter_config()

        loja = banco.CONFIG_PADRAO.copy()
        loja.update(dict(config))

        if loja.get("logo_proporcao") not in banco.PROPORCOES_LOGO:
            loja["logo_proporcao"] = "quadrado"

        if loja.get("mostrar_nome") not in ("0", "1"):
            loja["mostrar_nome"] = "1"

        if loja.get("banner_proporcao") not in banco.PROPORCOES_LOGO:
            loja["banner_proporcao"] = "quadrado"

    except Exception:
        app.logger.exception(
            "Erro ao carregar as configurações da loja."
        )

        loja = banco.CONFIG_PADRAO.copy()

    return {"loja": loja}


@app.context_processor
def injetar_carrinho():
    """
    Disponibiliza informações do carrinho e funções de preços.
    """

    return {
        "qtd_carrinho": sum(
            item.get("quantidade", 0)
            for item in session.get("carrinho", [])
        ),
        "em_promocao": em_promocao,
        "preco_final": preco_final,
        "percentual_desconto": percentual_desconto
    }


# =========================================================
# FUNÇÕES AUXILIARES
# =========================================================

def conectar_banco():
    conexao = sqlite3.connect(
        CAMINHO_BANCO,
        timeout=10
    )

    conexao.row_factory = sqlite3.Row
    conexao.execute("PRAGMA foreign_keys = ON")

    return conexao


def garantir_colunas_promocoes():
    """
    Cria as colunas de promoção caso ainda não existam.
    """

    conexao = conectar_banco()

    try:
        cursor = conexao.cursor()

        colunas = {
            coluna["name"]
            for coluna in cursor.execute(
                "PRAGMA table_info(produtos)"
            ).fetchall()
        }

        if not colunas:
            raise sqlite3.OperationalError(
                "A tabela produtos não foi encontrada."
            )

        if "preco_promocional" not in colunas:
            cursor.execute("""
                ALTER TABLE produtos
                ADD COLUMN preco_promocional REAL DEFAULT NULL
            """)

        if "mais_vendido" not in colunas:
            cursor.execute("""
                ALTER TABLE produtos
                ADD COLUMN mais_vendido INTEGER NOT NULL DEFAULT 0
            """)

        conexao.commit()

    except Exception:
        conexao.rollback()
        raise

    finally:
        conexao.close()


def somente_digitos(texto):
    return "".join(
        caractere
        for caractere in (texto or "")
        if caractere.isdigit()
    )


def ler_quantidade(padrao=1):
    try:
        return int(
            request.form.get("quantidade", padrao)
        )
    except (TypeError, ValueError):
        return 0


def em_promocao(produto):
    """
    Verifica se o produto possui preço promocional válido.
    """

    try:
        preco_normal = float(produto["preco"])
        preco_promocional = produto["preco_promocional"]

        return (
            preco_promocional is not None
            and 0 < float(preco_promocional) < preco_normal
        )

    except (
        KeyError,
        TypeError,
        ValueError,
        IndexError
    ):
        return False


def preco_final(produto):
    """
    Retorna o preço promocional válido ou o preço normal.
    """

    try:
        preco_normal = float(produto["preco"])

    except (
        KeyError,
        TypeError,
        ValueError,
        IndexError
    ):
        return 0.0

    try:
        preco_promocional = produto["preco_promocional"]

        if preco_promocional is not None:
            preco_promocional = float(preco_promocional)

            if 0 < preco_promocional < preco_normal:
                return preco_promocional

    except (
        KeyError,
        TypeError,
        ValueError,
        IndexError
    ):
        pass

    return preco_normal


def percentual_desconto(produto):
    """
    Calcula o percentual de desconto de um produto.
    """

    if not em_promocao(produto):
        return 0

    try:
        preco_normal = float(produto["preco"])
        preco_promocional = float(
            produto["preco_promocional"]
        )

        return round(
            (1 - preco_promocional / preco_normal) * 100
        )

    except (
        KeyError,
        TypeError,
        ValueError,
        ZeroDivisionError
    ):
        return 0



def montar_carrinho():
    """
    Devolve: (produtos_carrinho, valor_total, combos_carrinho)
    O valor_total já soma produtos e combos.
    """
    produtos_carrinho = []
    combos_carrinho = []
    valor_total = 0.0
    carrinho_atualizado = []

    for item in session.get("carrinho", []):
        if item.get("tipo", "produto") == "combo":
            try:
                id_combo = int(item["id_combo"])
                quantidade = int(item["quantidade"])
            except (KeyError, TypeError, ValueError):
                continue

            if quantidade <= 0:
                continue

            combo = banco.buscar_combo(id_combo)

            if combo is None or not combo.get("ativo", 1):
                continue

            quantidade = min(quantidade, int(combo.get("max_unidades", 0)))

            if quantidade <= 0:
                continue

            carrinho_atualizado.append({
                "tipo": "combo",
                "id_combo": id_combo,
                "quantidade": quantidade
            })

            subtotal = float(combo["preco"]) * quantidade

            combos_carrinho.append({
                "combo": combo,
                "quantidade": quantidade,
                "subtotal": subtotal
            })

            valor_total += subtotal
            continue

        try:
            id_produto = int(item["id_produto"])
            quantidade = int(item["quantidade"])
        except (KeyError, TypeError, ValueError):
            continue

        if quantidade <= 0:
            continue

        produto = banco.buscar_produto(id_produto)

        if produto is None:
            continue

        if not produto["ativo"]:
            continue

        if quantidade > produto["estoque"]:
            quantidade = int(produto["estoque"])

        if quantidade <= 0:
            continue

        carrinho_atualizado.append({
            "tipo": "produto",
            "id_produto": id_produto,
            "quantidade": quantidade
        })

        preco = preco_final(produto)
        subtotal = preco * quantidade

        produtos_carrinho.append({
            "produto": produto,
            "quantidade": quantidade,
            "subtotal": subtotal
        })

        valor_total += subtotal

    session["carrinho"] = carrinho_atualizado
    session.modified = True

    return produtos_carrinho, valor_total, combos_carrinho



def normalizar_preco(valor):
    if valor is None:
        raise ValueError("Informe um preço.")

    valor = str(valor).strip().replace(",", ".")

    try:
        preco = float(valor)
    except (ValueError, TypeError):
        raise ValueError("Informe um preço válido.")

    if preco <= 0:
        raise ValueError("O preço deve ser maior que zero.")

    return preco

def como_dicionario(registro):
    if registro is None:
        return None

    if isinstance(registro, dict):
        return registro

    return dict(registro)


# =========================================================
# AUTENTICAÇÃO E PROTEÇÃO DE ROTAS
# =========================================================

def cliente_logado():
    return session.get("cliente_id") is not None


def administrador_logado():
    return session.get("admin_id") is not None


def exigir_cliente(funcao):
    @wraps(funcao)
    def wrapper(*args, **kwargs):
        if not cliente_logado():
            flash(
                "Entre na sua conta de cliente para continuar.",
                "erro"
            )

            return redirect(url_for("login_cliente"))

        return funcao(*args, **kwargs)

    return wrapper


def exigir_administrador(funcao):
    @wraps(funcao)
    def wrapper(*args, **kwargs):
        if not administrador_logado():
            flash(
                "Faça login como administrador para acessar esta área.",
                "erro"
            )

            return redirect(url_for("login_admin"))

        return funcao(*args, **kwargs)

    return wrapper


# =========================================================
# LOJA - PÁGINA INICIAL
# =========================================================

@app.route("/")
def index():
    try:
        garantir_colunas_promocoes()

        config = banco.obter_config()

        loja = banco.CONFIG_PADRAO.copy()
        loja.update(dict(config))

        produtos = banco.listar_produtos() or []

        # Não exibe produtos inativos para os clientes.
        produtos_ativos = [
            produto
            for produto in produtos
            if produto["ativo"] == 1
        ]

        combos = banco.listar_combos(
            apenas_ativos=True
        ) or []

        conexao = conectar_banco()

        try:
            promocoes = conexao.execute("""
                SELECT *
                FROM produtos
                WHERE ativo = 1
                  AND preco_promocional IS NOT NULL
                  AND preco_promocional > 0
                  AND preco_promocional < preco
                ORDER BY nome_produto
            """).fetchall()

            mais_vendidos = conexao.execute("""
                SELECT *
                FROM produtos
                WHERE ativo = 1
                  AND mais_vendido = 1
                ORDER BY nome_produto
            """).fetchall()

        finally:
            conexao.close()

        return render_template(
            "loja_home.html",
            loja=loja,
            produto=produtos_ativos,
            produtos=produtos_ativos,
            combos=combos,
            promocoes=promocoes,
            mais_vendidos=mais_vendidos
        )

    except Exception:
        app.logger.exception(
            "Erro ao carregar a página inicial da loja."
        )

        flash(
            "Não foi possível carregar todos os dados da loja.",
            "erro"
        )

        return render_template(
            "loja_home.html",
            loja=banco.CONFIG_PADRAO.copy(),
            produto=[],
            produtos=[],
            combos=[],
            promocoes=[],
            mais_vendidos=[]
        )


# =========================================================
# ADMINISTRAÇÃO - PRODUTOS
# =========================================================

@app.route("/admin/produtos")
@exigir_administrador
def admin_produtos():
    produtos = banco.listar_produtos()

    return render_template(
        "produtos.html",
        produto=produtos
    )


@app.route(
    "/produtos/cadastrar",
    methods=["GET", "POST"]
)
@exigir_administrador
def cadastrar_produtos():
    if request.method == "POST":
        nome_produto = request.form.get("nome_produto")
        descricao = request.form.get("descricao")
        preco = request.form.get("preco")
        estoque = request.form.get("estoque")

        valido, mensagem = validar_nomeProduto(
            nome_produto
        )

        if not valido:
            flash(mensagem, "erro")
            return render_template(
                "cadastrar_produtos.html"
            )

        valido, mensagem = validar_preco(preco)

        if not valido:
            flash(mensagem, "erro")
            return render_template(
                "cadastrar_produtos.html"
            )

        valido, mensagem = validar_estoque(estoque)

        if not valido:
            flash(mensagem, "erro")
            return render_template(
                "cadastrar_produtos.html"
            )

        preco = (
            str(preco).replace(",", ".")
        )

        estoque = int(estoque)

        try:
            preco = normalizar_preco(request.form.get("preco"))
            nome_imagem = salvar_imagem(request.files.get("imagem"))
        except ValueError as erro:
            flash(str(erro), "erro")
            return render_template("cadastrar_produtos.html")

        banco.adicionar_produto(
            nome_produto,
            descricao,
            preco,
            estoque,
            nome_imagem
        )

        flash(
            "Produto cadastrado com sucesso!",
            "success"
        )

        return redirect(
            url_for("admin_produtos")
        )

    return render_template(
        "cadastrar_produtos.html"
    )


@app.route(
    "/produtos/editar/<int:id_produtos>",
    methods=["GET", "POST"]
)
@exigir_administrador
def editar_produto(id_produtos):
    produto = banco.buscar_produto(id_produtos)

    if produto is None:
        flash("Produto não encontrado!", "erro")
        return redirect(url_for("admin_produtos"))

    if request.method == "POST":
        nome_produto = request.form.get("nome_produto")
        descricao = request.form.get("descricao")
        preco = request.form.get("preco")
        estoque = request.form.get("estoque")

        valido, mensagem = validar_nomeProduto(
            nome_produto
        )

        if not valido:
            flash(mensagem, "erro")
            return render_template(
                "editar_produto.html",
                produto=produto
            )

        valido, mensagem = validar_preco(preco)

        if not valido:
            flash(mensagem, "erro")
            return render_template(
                "editar_produto.html",
                produto=produto
            )

        valido, mensagem = validar_estoque(estoque)

        if not valido:
            flash(mensagem, "erro")
            return render_template(
                "editar_produto.html",
                produto=produto
            )

        preco = (
            str(preco).replace(",", ".")
        )

        estoque = int(estoque)
        try:
            preco = normalizar_preco(request.form.get("preco"))
            nova_imagem = salvar_imagem(request.files.get("imagem"))
        except ValueError as erro:
            flash(str(erro), "erro")
            return render_template(
                "editar_produto.html",
                produto=produto
            )

        if nova_imagem:
            nome_imagem = nova_imagem

        banco.atualizar_produto(
            id_produtos,
            nome_produto,
            descricao,
            preco,
            estoque,
            nome_imagem
        )
        if nova_imagem and produto["imagem"]:
            remover_imagem(produto["imagem"])

        flash(
            "Produto atualizado com sucesso!",
            "success"
        )

        return redirect(
            url_for("admin_produtos")
        )

    return render_template(
        "editar_produto.html",
        produto=produto
    )


@app.route(
    "/produtos/alterar-status/<int:id_produto>",
    methods=["POST"]
)
@exigir_administrador
def alterar_status_produto(id_produto):
    produto = banco.buscar_produto(id_produto)

    if produto is None:
        flash("Produto não encontrado!", "erro")
        return redirect(url_for("admin_produtos"))

    status_atual = produto["ativo"]
    novo_status = 0 if status_atual else 1

    banco.atualizar_status_produto(
        id_produto,
        novo_status
    )

    if novo_status:
        flash(
            "Produto ativado com sucesso!",
            "success"
        )
    else:
        flash(
            "Produto inativado com sucesso!",
            "success"
        )

    return redirect(
        url_for("admin_produtos")
    )


@app.route(
    "/produtos/excluir/<int:id_produto>",
    methods=["POST"]
)
@exigir_administrador
def excluir_produto(id_produto):
    produto = banco.buscar_produto(id_produto)

    if produto is None:
        flash("Produto não encontrado!", "erro")
        return redirect(url_for("admin_produtos"))

    banco.excluir_produto(id_produto)

    flash(
        "Produto excluído com sucesso!",
        "success"
    )

    return redirect(
        url_for("admin_produtos")
    )


# =========================================================
# ADMINISTRAÇÃO - CLIENTES
# =========================================================

@app.route("/clientes")
@exigir_administrador
def clientes():
    lista_clientes = banco.listar_clientes()

    return render_template(
        "clientes.html",
        clientes=lista_clientes
    )


@app.route(
    "/clientes/cadastrar",
    methods=["GET", "POST"]
)
@exigir_administrador
def cadastrar_clientes():
    if request.method == "POST":
        nome_cliente = request.form.get("nome_cliente")
        telefone = request.form.get("telefone")
        cpf = request.form.get("cpf")
        cep = request.form.get("cep")
        endereco = request.form.get("endereco")

        validacoes = [
            validar_nomeCliente(nome_cliente),
            validar_telefone(telefone),
            validar_cpf(cpf),
            validar_cep(cep),
            validar_endereco(endereco)
        ]

        for valido, mensagem in validacoes:
            if not valido:
                flash(mensagem, "erro")
                return render_template(
                    "cadastrar_clientes.html"
                )

        banco.adicionar_cliente(
            nome_cliente,
            telefone,
            cpf,
            cep,
            endereco
        )

        flash(
            "Cliente cadastrado com sucesso!",
            "success"
        )

        return redirect(
            url_for("clientes")
        )

    return render_template(
        "cadastrar_clientes.html"
    )


@app.route(
    "/clientes/editar/<int:id_cliente>",
    methods=["GET", "POST"]
)
@exigir_administrador
def editar_cliente(id_cliente):
    cliente = banco.buscar_cliente(id_cliente)

    if cliente is None:
        flash("Cliente não encontrado!", "erro")
        return redirect(url_for("clientes"))

    if request.method == "POST":
        nome_cliente = request.form.get("nome_cliente")
        telefone = request.form.get("telefone")
        cpf = request.form.get("cpf")
        cep = request.form.get("cep")
        endereco = request.form.get("endereco")

        validacoes = [
            validar_nomeCliente(nome_cliente),
            validar_telefone(telefone),
            validar_cpf(cpf),
            validar_cep(cep),
            validar_endereco(endereco)
        ]

        for valido, mensagem in validacoes:
            if not valido:
                flash(mensagem, "erro")
                return render_template(
                    "editar_cliente.html",
                    cliente=cliente
                )

        banco.atualizar_cliente(
            id_cliente,
            nome_cliente,
            telefone,
            cpf,
            cep,
            endereco
        )

        flash(
            "Cliente atualizado com sucesso!",
            "success"
        )

        return redirect(
            url_for("clientes")
        )

    return render_template(
        "editar_cliente.html",
        cliente=cliente
    )


@app.route(
    "/clientes/excluir/<int:id_cliente>",
    methods=["POST"]
)
@exigir_administrador
def excluir_cliente(id_cliente):
    cliente = banco.buscar_cliente(id_cliente)

    if cliente is None:
        flash("Cliente não encontrado!", "erro")
        return redirect(url_for("clientes"))

    banco.excluir_cliente(id_cliente)

    flash(
        "Cliente excluído com sucesso!",
        "success"
    )

    return redirect(
        url_for("clientes")
    )


# =========================================================
# ADMINISTRAÇÃO - PEDIDOS
# =========================================================

@app.route("/pedido")
@exigir_administrador
def pedido():
    lista_pedidos = banco.listar_pedido()

    return render_template(
        "pedido.html",
        pedido=lista_pedidos
    )


@app.route("/pedido/<int:id_pedido>")
@exigir_administrador
def visualizar_pedido(id_pedido):
    pedido_encontrado = banco.buscar_pedido(
        id_pedido
    )

    if pedido_encontrado is None:
        flash("Pedido não encontrado!", "erro")
        return redirect(url_for("pedido"))

    itens_pedido = banco.listar_itens_pedidos(
        id_pedido
    )

    return render_template(
        "visualizar_pedido.html",
        pedido=pedido_encontrado,
        itens_pedido=itens_pedido
    )


@app.route(
    "/pedido/<int:id_pedido>/status",
    methods=["POST"]
)
@exigir_administrador
def atualizar_status_pedido(id_pedido):
    pedido_encontrado = banco.buscar_pedido(
        id_pedido
    )

    if pedido_encontrado is None:
        flash("Pedido não encontrado!", "erro")
        return redirect(url_for("pedido"))

    status = request.form.get("status")

    banco.atualizar_pedido_status(
        id_pedido,
        status
    )

    flash(
        "Status do pedido atualizado com sucesso!",
        "success"
    )

    return redirect(
        url_for(
            "visualizar_pedido",
            id_pedido=id_pedido
        )
    )


@app.route(
    "/pedido/item/<int:id_pedido>/excluir",
    methods=["POST"]
)
@exigir_administrador
def excluir_item_pedido(id_pedido):
    banco.excluir_item_pedido(id_pedido)

    flash(
        "Item removido do pedido com sucesso!",
        "success"
    )

    return redirect(
        request.referrer or url_for("pedido")
    )


# =========================================================
# CARRINHO
# =========================================================

@app.route("/carrinho")

def carrinho():
    produtos_carrinho, valor_total, combos_carrinho = montar_carrinho()

    return render_template(
        "loja_carrinho.html",
        produtos_carrinho=produtos_carrinho,
        combos_carrinho=combos_carrinho,
        valor_total=valor_total
    )


@app.route(
    "/carrinho/adicionar/<int:id_produto>",
    methods=["POST"]
)
def adicionar_carrinho(id_produto):
    produto = banco.buscar_produto(id_produto)

    if produto is None:
        flash("Produto não encontrado!", "erro")
        return redirect(url_for("produtos"))

    if not produto["ativo"]:
        flash(
            "Este produto não está disponível.",
            "erro"
        )
        return redirect(url_for("produtos"))

    quantidade = ler_quantidade()

    if quantidade <= 0:
        flash(
            "A quantidade deve ser maior que zero.",
            "erro"
        )
        return redirect(url_for("produtos"))

    if quantidade > produto["estoque"]:
        flash(
            "Quantidade maior que o estoque disponível.",
            "erro"
        )
        return redirect(url_for("produtos"))

    carrinho_atual = session.get("carrinho", [])

    for item in carrinho_atual:
        if (
            item.get("tipo", "produto") == "produto"
            and item.get("id_produto") == id_produto
        ):
            nova_quantidade = (
                item["quantidade"] + quantidade
            )

            if nova_quantidade > produto["estoque"]:
                flash(
                    "Quantidade solicitada maior que o estoque disponível.",
                    "erro"
                )
                return redirect(url_for("produtos"))

            item["quantidade"] = nova_quantidade
            break

    else:
        carrinho_atual.append({
            "tipo": "produto",
            "id_produto": id_produto,
            "quantidade": quantidade
        })

    session["carrinho"] = carrinho_atual
    session.modified = True

    flash(
        "Produto adicionado ao carrinho!",
        "success"
    )

    return redirect(
        url_for("carrinho")
    )


@app.route(
    "/carrinho/remover/<int:id_produto>",
    methods=["POST"]
)
def remover_carrinho(id_produto):
    carrinho_atual = [
        item
        for item in session.get("carrinho", [])
        if not (
            item.get("tipo", "produto") == "produto"
            and item.get("id_produto") == id_produto
        )
    ]

    session["carrinho"] = carrinho_atual
    session.modified = True

    flash(
        "Produto removido do carrinho.",
        "success"
    )

    return redirect(
        url_for("carrinho")
    )


@app.route(
    "/carrinho/alterar/<int:id_produto>",
    methods=["POST"]
)
def alterar_quantidade_carrinho(id_produto):
    nova_quantidade = ler_quantidade()
    produto = banco.buscar_produto(id_produto)

    if produto is None:
        flash("Produto não encontrado.", "erro")
        return redirect(url_for("carrinho"))

    if nova_quantidade <= 0:
        flash(
            "A quantidade mínima é 1. Para retirar o item, use Remover.",
            "erro"
        )
        return redirect(url_for("carrinho"))

    if nova_quantidade > produto["estoque"]:
        flash(
            "Quantidade maior que o estoque disponível.",
            "erro"
        )
        return redirect(url_for("carrinho"))

    carrinho_atual = session.get("carrinho", [])

    for item in carrinho_atual:
        if (
            item.get("tipo", "produto") == "produto"
            and item.get("id_produto") == id_produto
        ):
            item["quantidade"] = nova_quantidade
            break

    session["carrinho"] = carrinho_atual
    session.modified = True

    return redirect(
        url_for("carrinho")
    )


@app.route(
    "/carrinho/limpar",
    methods=["POST"]
)
def limpar_carrinho():
    session["carrinho"] = []
    session.modified = True

    flash(
        "Carrinho esvaziado.",
        "success"
    )

    return redirect(
        url_for("carrinho")
    )


# =========================================================
# FINALIZAÇÃO E ACOMPANHAMENTO DO PEDIDO
# =========================================================

@app.route("/checkout")
def checkout():
    produtos_carrinho, valor_total, combos_carrinho = montar_carrinho()

    if not produtos_carrinho and not combos_carrinho:
        flash("Seu carrinho está vazio.", "erro")
        return redirect(url_for("carrinho"))

    return render_template(
        "loja_checkout.html",
        produtos_carrinho=produtos_carrinho,
        combos_carrinho=combos_carrinho,
        valor_total=valor_total,
        dados=None
    )

@app.route(
    "/pedido/criar",
    methods=["POST"]
)
def criar_pedido():
    produtos_carrinho, valor_total, combos_carrinho = montar_carrinho()

    if not produtos_carrinho and not combos_carrinho:
        flash(
            "Seu carrinho está vazio.",
            "erro"
        )
        return redirect(url_for("carrinho"))

    dados = {
        "nome_cliente": request.form.get(
            "nome_cliente", ""
        ).strip(),
        "telefone": somente_digitos(
            request.form.get("telefone")
        ),
        "cpf": somente_digitos(
            request.form.get("cpf")
        ),
        "cep": somente_digitos(
            request.form.get("cep")
        ),
        "endereco": request.form.get(
            "endereco", ""
        ).strip()
    }

    def voltar_ao_checkout(mensagem):
        flash(mensagem, "erro")

        return render_template(
            "loja_checkout.html",
            produtos_carrinho=produtos_carrinho,
            combos_carrinho=combos_carrinho,
            valor_total=valor_total,
            dados=dados
        )

    validacoes = [
        validar_nomeCliente(dados["nome_cliente"]),
        validar_telefone(dados["telefone"]),
        validar_cpf(dados["cpf"]),
        validar_cep(dados["cep"]),
        validar_endereco(dados["endereco"])
    ]

    for valido, mensagem in validacoes:
        if not valido:
            return voltar_ao_checkout(mensagem)

    itens = [
        (
            item["produto"]["id_produto"],
            item["quantidade"]
        )
        for item in produtos_carrinho
    ]

    try:
        id_pedido = banco_loja.finalizar_compra(
            dados,
            itens,
            [
                (c["combo"]["id_combo"], c["quantidade"])
                for c in combos_carrinho
            ]
        )

    except ValueError as erro:
        return voltar_ao_checkout(str(erro))

    except Exception:
        app.logger.exception("Erro ao criar pedido.")

        return voltar_ao_checkout(
            "Não foi possível concluir o pedido. Tente novamente."
        )

    session["carrinho"] = []
    session.modified = True

    flash(
        "Pedido realizado com sucesso!",
        "success"
    )

    return redirect(
        url_for(
            "pedido_confirmado",
            id_pedido=id_pedido,
            cpf=dados["cpf"]
        )
    )


@app.route(
    "/pedido/<int:id_pedido>/confirmado"
)
def pedido_confirmado(id_pedido):
    cpf = somente_digitos(
        request.args.get("cpf")
    )

    pedido_encontrado = banco_loja.buscar_pedido_do_cliente(
        id_pedido,
        cpf
    )

    if pedido_encontrado is None:
        flash(
            "Pedido não encontrado. Consulte pelo seu CPF.",
            "erro"
        )
        return redirect(
            url_for("meus_pedidos")
        )

    itens_pedido = banco_loja.listar_itens_com_nome(
        id_pedido
    )

    return render_template(
        "loja_pedido_confirmado.html",
        pedido=pedido_encontrado,
        itens_pedido=itens_pedido
    )


@app.route("/meus-pedidos")
def meus_pedidos():
    cpf = somente_digitos(
        request.args.get("cpf")
    )

    pedidos = (
        banco_loja.listar_pedidos_por_cpf(cpf)
        if cpf
        else []
    )

    return render_template(
        "loja_meus_pedidos.html",
        pedidos=pedidos
    )


# =========================================================
# IMAGENS
# =========================================================

def salvar_imagem(arquivo):
    if not arquivo or not arquivo.filename:
        return None

    nome_seguro = secure_filename(
        arquivo.filename
    )

    extensao = os.path.splitext(
        nome_seguro
    )[1].lower()

    if extensao not in EXTENSOES_PERMITIDAS:
        raise ValueError(
            "Escolha uma imagem JPG, PNG ou WEBP."
        )

    nome_imagem = uuid.uuid4().hex + extensao

    caminho = os.path.join(
        PASTA_IMAGENS,
        nome_imagem
    )

    arquivo.save(caminho)

    return nome_imagem


def remover_imagem(nome_imagem):
    """
    Remove uma imagem da pasta static/imagens.
    """

    if not nome_imagem:
        return

    nome_imagem = os.path.basename(
        nome_imagem
    )

    caminho_imagem = os.path.join(
        PASTA_IMAGENS,
        nome_imagem
    )

    if os.path.isfile(caminho_imagem):
        try:
            os.remove(caminho_imagem)

        except OSError as erro:
            app.logger.warning(
                "Não foi possível remover a imagem %s: %s",
                nome_imagem,
                erro
            )


# =========================================================
# LOJA - PRODUTOS, COMBOS E BUSCA
# =========================================================

@app.route("/produtos")
def produtos():
    lista_produtos = banco.listar_produtos() or []

    combos = banco.listar_combos(
        apenas_ativos=True
    ) or []

    # Produtos inativos não aparecem para clientes.
    lista_produtos = [
        produto
        for produto in lista_produtos
        if produto["ativo"] == 1
    ]

    busca = request.args.get(
        "q", ""
    ).strip().lower()

    if busca:
        lista_produtos = [
            produto
            for produto in lista_produtos
            if busca in (
                produto["nome_produto"] or ""
            ).lower()
            or busca in (
                produto["descricao"] or ""
            ).lower()
        ]

        combos = [
            combo
            for combo in combos
            if busca in (
                combo["nome"] or ""
            ).lower()
            or busca in (
                combo["descricao"] or ""
            ).lower()
        ]

    return render_template(
        "loja_produtos.html",
        produto=lista_produtos,
        produtos=lista_produtos,
        combos=combos
    )


# =========================================================
# GERENCIAMENTO DE COMBOS
# =========================================================

@app.route("/admin/combos")
@exigir_administrador
def admin_listar_combos():
    lista_combos = banco.listar_combos(
        apenas_ativos=False
    )

    return render_template(
        "admin_combos.html",
        combos=lista_combos
    )


@app.route(
    "/admin/combos/novo",
    methods=["GET", "POST"]
)
@exigir_administrador
def admin_cadastrar_combo():
    produtos_cadastrados = banco.listar_produtos() or []

    if request.method == "POST":
        nome = request.form.get(
            "nome", ""
        ).strip()

        descricao = request.form.get(
            "descricao", ""
        ).strip()

        if not nome:
            flash(
                "Informe o nome do combo.",
                "erro"
            )

            return render_template(
                "admin_combo_form.html",
                combo=None,
                produtos=produtos_cadastrados
            )

        try:
            preco = float(
                request.form.get(
                    "preco", "0"
                ).replace(",", ".")
            )

            if preco <= 0:
                raise ValueError

        except (TypeError, ValueError):
            flash(
                "Informe um preço válido.",
                "erro"
            )

            return render_template(
                "admin_combo_form.html",
                combo=None,
                produtos=produtos_cadastrados
            )

        itens = {}

        for produto in produtos_cadastrados:
            id_produto = produto["id_produto"]

            valor = request.form.get(
                f"qtd_{id_produto}", "0"
            )

            try:
                quantidade = int(valor)

            except (TypeError, ValueError):
                quantidade = -1

            if quantidade < 0:
                flash(
                    f"Quantidade inválida para {produto['nome_produto']}.",
                    "erro"
                )

                return render_template(
                    "admin_combo_form.html",
                    combo=None,
                    produtos=produtos_cadastrados
                )

            if quantidade > 0:
                if quantidade > produto["estoque"]:
                    flash(
                        f"Estoque insuficiente para {produto['nome_produto']}.",
                        "erro"
                    )

                    return render_template(
                        "admin_combo_form.html",
                        combo=None,
                        produtos=produtos_cadastrados
                    )

                itens[id_produto] = quantidade

        if not itens:
            flash(
                "Selecione pelo menos um produto para o combo.",
                "erro"
            )

            return render_template(
                "admin_combo_form.html",
                combo=None,
                produtos=produtos_cadastrados
            )

        arquivo = request.files.get("imagem")

        try:
            imagem = salvar_imagem(arquivo)

            banco.adicionar_combo(
                nome,
                descricao,
                preco,
                imagem,
                itens
            )

        except (ValueError, sqlite3.Error) as erro:
            app.logger.exception(
                "Erro ao cadastrar combo."
            )

            flash(
                f"Não foi possível cadastrar o combo: {erro}",
                "erro"
            )

            return render_template(
                "admin_combo_form.html",
                combo=None,
                produtos=produtos_cadastrados
            )

        flash(
            "Combo cadastrado com sucesso!",
            "success"
        )

        return redirect(
            url_for("admin_listar_combos")
        )

    return render_template(
        "admin_combo_form.html",
        combo=None,
        produtos=produtos_cadastrados
    )


@app.route(
    "/admin/combos/editar/<int:id_combo>",
    methods=["GET", "POST"]
)
@exigir_administrador
def admin_editar_combo(id_combo):
   
        
    combo = como_dicionario(
        banco.buscar_combo(id_combo)
    )

    if combo is None:
        flash("Combo não encontrado.", "erro")
        return redirect(url_for("admin_listar_combos"))

    produtos_cadastrados = banco.listar_produtos() or []

    if request.method == "POST":
        nome = request.form.get(
            "nome", ""
        ).strip()

        descricao = request.form.get(
            "descricao", ""
        ).strip()

        if not nome:
            flash(
                "Informe o nome do combo.",
                "erro"
            )

            return render_template(
                "admin_combo_form.html",
                combo=combo,
                produtos=produtos_cadastrados
            )

        try:
            preco = float(
                request.form.get(
                    "preco", "0"
                ).replace(",", ".")
            )

            if preco <= 0:
                raise ValueError

        except (TypeError, ValueError):
            flash(
                "Informe um preço válido.",
                "erro"
            )

            return render_template(
                "admin_combo_form.html",
                combo=combo,
                produtos=produtos_cadastrados
            )

        itens = {}

        for produto in produtos_cadastrados:
            id_produto = produto["id_produto"]

            valor = request.form.get(
                f"qtd_{id_produto}", "0"
            )

            try:
                quantidade = int(valor)

            except (TypeError, ValueError):
                quantidade = -1

            if quantidade < 0:
                flash(
                    f"Quantidade inválida para {produto['nome_produto']}.",
                    "erro"
                )

                return render_template(
                    "admin_combo_form.html",
                    combo=combo,
                    produtos=produtos_cadastrados
                )

            if quantidade > 0:
                if quantidade > produto["estoque"]:
                    flash(
                        f"Estoque insuficiente para {produto['nome_produto']}.",
                        "erro"
                    )

                    return render_template(
                        "admin_combo_form.html",
                        combo=combo,
                        produtos=produtos_cadastrados
                    )

                itens[id_produto] = quantidade

        if not itens:
            flash(
                "Selecione pelo menos um produto para o combo.",
                "erro"
            )

            return render_template(
                "admin_combo_form.html",
                combo=combo,
                produtos=produtos_cadastrados
            )

        imagem_atual = combo.get("imagem") or ""
        arquivo = request.files.get("imagem")

        remover = (
            request.form.get("remover_imagem") == "on"
        )

        try:
            if remover:
                imagem = None

            elif arquivo and arquivo.filename:
                imagem = salvar_imagem(arquivo)

            else:
                imagem = imagem_atual

            banco.atualizar_combo(
                id_combo,
                nome,
                descricao,
                preco,
                imagem,
                itens
            )

            if (
                imagem_atual
                and imagem != imagem_atual
            ):
                remover_imagem(imagem_atual)

        except (ValueError, sqlite3.Error) as erro:
            app.logger.exception(
                "Erro ao atualizar combo."
            )

            flash(
                f"Não foi possível atualizar o combo: {erro}",
                "erro"
            )

            return render_template(
                "admin_combo_form.html",
                combo=combo,
                produtos=produtos_cadastrados
            )

        flash(
            "Combo atualizado com sucesso!",
            "success"
        )

        return redirect(
            url_for("admin_listar_combos")
        )

    return render_template(
        "admin_combo_form.html",
        combo=combo,
        produtos=produtos_cadastrados
    )


@app.route(
    "/admin/combos/status/<int:id_combo>",
    methods=["POST"]
)
@exigir_administrador
def admin_alterar_status_combo(id_combo):
    combo = banco.buscar_combo(id_combo)

    if combo is None:
        flash(
            "Combo não encontrado.",
            "erro"
        )

        return redirect(
            url_for("admin_listar_combos")
        )

    novo_status = (
        0 if combo["ativo"] == 1 else 1
    )

    banco.atualizar_status_combo(
        id_combo,
        novo_status
    )

    if novo_status:
        flash(
            "Combo ativado com sucesso!",
            "success"
        )
    else:
        flash(
            "Combo inativado com sucesso!",
            "success"
        )

    return redirect(
        url_for("admin_listar_combos")
    )


@app.route(
    "/admin/combos/excluir/<int:id_combo>",
    methods=["POST"]
)
@exigir_administrador
def admin_excluir_combo(id_combo):
    combo = banco.buscar_combo(id_combo)

    if combo is None:
        flash(
            "Combo não encontrado.",
            "erro"
        )

        return redirect(
            url_for("admin_listar_combos")
        )

    banco.excluir_combo(id_combo)

    if combo.get("imagem"):
        remover_imagem(combo["imagem"])

    flash(
        "Combo excluído com sucesso!",
        "success"
    )

    return redirect(
        url_for("admin_listar_combos")
    )


# =========================================================
# ADMINISTRAÇÃO - PROMOÇÕES
# =========================================================

@app.route(
    "/admin/promocoes",
    methods=["GET", "POST"]
)
@exigir_administrador
def admin_promocoes():
    try:
        garantir_colunas_promocoes()

        conexao = conectar_banco()

        try:
            cursor = conexao.cursor()

            if request.method == "POST":
                produtos_db = cursor.execute("""
                    SELECT id_produto, preco
                    FROM produtos
                """).fetchall()

                atualizacoes = []

                # Valida todos os preços antes de salvar.
                for item in produtos_db:
                    id_produto = item["id_produto"]
                    preco_normal = float(
                        item["preco"] or 0
                    )

                    valor = request.form.get(
                        f"promo_{id_produto}", ""
                    ).strip()

                    if valor:
                        try:
                            preco_promocional = float(
                                valor.replace(",", ".")
                            )

                        except ValueError:
                            flash(
                                f"Preço promocional inválido para o produto {id_produto}.",
                                "erro"
                            )

                            return redirect(
                                url_for("admin_promocoes")
                            )

                        if (
                            preco_promocional <= 0
                            or preco_promocional >= preco_normal
                        ):
                            flash(
                                f"O preço promocional do produto {id_produto} "
                                "deve ser maior que zero e menor que o preço normal.",
                                "erro"
                            )

                            return redirect(
                                url_for("admin_promocoes")
                            )

                    else:
                        preco_promocional = None

                    mais_vendido = (
                        1
                        if f"mv_{id_produto}" in request.form
                        else 0
                    )

                    atualizacoes.append((
                        preco_promocional,
                        mais_vendido,
                        id_produto
                    ))

                cursor.executemany("""
                    UPDATE produtos
                    SET preco_promocional = ?,
                        mais_vendido = ?
                    WHERE id_produto = ?
                """, atualizacoes)

                conexao.commit()

                flash(
                    "Promoções salvas com sucesso!",
                    "success"
                )

                return redirect(
                    url_for("admin_promocoes")
                )

            produtos_db = cursor.execute("""
                SELECT *
                FROM produtos
                ORDER BY nome_produto
            """).fetchall()

            return render_template(
                "promocoes.html",
                produto=produtos_db,
                em_promocao=em_promocao,
                percentual_desconto=percentual_desconto,
                preco_final=preco_final
            )

        finally:
            conexao.close()

    except sqlite3.Error:
        app.logger.exception(
            "Erro ao carregar ou salvar promoções."
        )

        flash(
            "Erro ao acessar o banco de dados das promoções.",
            "erro"
        )

        return redirect(
            url_for("admin_produtos")
        )


# =========================================================
# CARRINHO - COMBOS
# =========================================================

@app.route(
    "/carrinho/adicionar-combo/<int:id_combo>",
    methods=["POST"]
)
def adicionar_combo_carrinho(id_combo):
    combo = banco.buscar_combo(id_combo)

    if combo is None:
        flash("Combo não encontrado!", "erro")
        return redirect(url_for("produtos"))

    if not combo.get("ativo", 1):
        flash("Este combo não está disponível!", "erro")
        return redirect(url_for("produtos"))

    quantidade = ler_quantidade()
    maximo = int(combo.get("max_unidades", 0))

    if quantidade <= 0:
        flash("A quantidade deve ser maior que zero.", "erro")
        return redirect(url_for("produtos"))

    carrinho_atual = session.get("carrinho", [])

    item_existente = next(
        (
            item
            for item in carrinho_atual
            if item.get("tipo") == "combo"
            and item.get("id_combo") == id_combo
        ),
        None
    )

    ja_no_carrinho = (
        item_existente.get("quantidade", 0) if item_existente else 0
    )

    if ja_no_carrinho + quantidade > maximo:
        flash(
            "Quantidade maior que o estoque disponível para este combo.",
            "erro"
        )
        return redirect(url_for("produtos"))

    if item_existente:
        item_existente["quantidade"] = ja_no_carrinho + quantidade
    else:
        carrinho_atual.append({
            "tipo": "combo",
            "id_combo": id_combo,
            "quantidade": quantidade
        })

    session["carrinho"] = carrinho_atual
    session.modified = True

    flash("Combo adicionado ao carrinho!", "success")

    return redirect(url_for("carrinho"))

@app.route("/carrinho/remover-combo/<int:id_combo>", methods=["POST"])
def remover_combo_carrinho(id_combo):
    session["carrinho"] = [
        item
        for item in session.get("carrinho", [])
        if not (
            item.get("tipo") == "combo"
            and item.get("id_combo") == id_combo
        )
    ]
    session.modified = True

    flash("Combo removido do carrinho.", "success")
    return redirect(url_for("carrinho"))


@app.route("/carrinho/alterar-combo/<int:id_combo>", methods=["POST"])
def alterar_quantidade_combo(id_combo):
    nova_quantidade = ler_quantidade()
    combo = banco.buscar_combo(id_combo)

    if combo is None:
        flash("Combo não encontrado.", "erro")
        return redirect(url_for("carrinho"))

    if nova_quantidade <= 0:
        flash("A quantidade mínima é 1. Para retirar o item, use Remover.", "erro")
        return redirect(url_for("carrinho"))

    if nova_quantidade > int(combo.get("max_unidades", 0)):
        flash("Quantidade maior que o estoque disponível.", "erro")
        return redirect(url_for("carrinho"))

    for item in session.get("carrinho", []):
        if item.get("tipo") == "combo" and item.get("id_combo") == id_combo:
            item["quantidade"] = nova_quantidade
            break

    session.modified = True
    return redirect(url_for("carrinho"))

# =========================================================
# ADMINISTRAÇÃO - APARÊNCIA DA LOJA
# =========================================================

@app.route(
    "/admin/personalizar",
    methods=["GET", "POST"]
)
@exigir_administrador
def admin_personalizar():
    config = banco.obter_config()

    if request.method == "POST":
        nome_loja = request.form.get(
            "nome_loja", ""
        ).strip()

        if len(nome_loja) < 2:
            flash(
                "Informe um nome válido para a loja.",
                "erro"
            )

            return render_template(
                "admin_personalizar.html",
                config=config
            )

        proporcao = request.form.get("banner_proporcao", "quadrado")
        if proporcao not in banco.PROPORCOES_LOGO:
            flash("Selecione uma proporção válida para a imagem.", "erro")
            return render_template("admin_personalizar.html", config=config)

        try:
            tamanho = int(request.form.get("banner_tamanho", ""))
        except ValueError:
            tamanho = None

        if (tamanho is None
                or not (banco.TAMANHO_IMAGEM_MIN <= tamanho
                        <= banco.TAMANHO_IMAGEM_MAX)):
            flash("O tamanho da imagem deve ficar entre "
                  f"{banco.TAMANHO_IMAGEM_MIN} e "
                  f"{banco.TAMANHO_IMAGEM_MAX} px.", "erro")
            return render_template("admin_personalizar.html", config=config)

        novos = {
            "nome_loja": nome_loja,
            "banner_proporcao": proporcao,
            "banner_tamanho": tamanho,
            "banner_titulo": request.form.get("banner_titulo", "").strip(),
            "banner_texto": request.form.get("banner_texto", "").strip()
        }

        imagens_antigas = []

        # Processa logo e banner separadamente.
        for campo, campo_remover in (
            ("banner_imagem", "remover_banner"),
        ):
            imagem_atual = config.get(campo, "") or ""

            try:
                nova_imagem = salvar_imagem(
                    request.files.get(campo)
                )

            except ValueError as erro:
                flash(str(erro), "erro")

                return render_template(
                    "admin_personalizar.html",
                    config=config
                )

            if nova_imagem:
                novos[campo] = nova_imagem

                if imagem_atual:
                    imagens_antigas.append(imagem_atual)

            elif request.form.get(campo_remover):
                novos[campo] = ""

                if imagem_atual:
                    imagens_antigas.append(imagem_atual)

            else:
                # Se não houver upload ou pedido de remoção,
                # mantém a imagem já cadastrada.
                novos[campo] = imagem_atual

        try:
            banco.salvar_config(novos)

        except Exception:
            app.logger.exception(
                "Erro ao salvar a personalização da loja."
            )

            # Remove imagens novas se não foi possível salvar.
            for campo in ("banner_imagem"):
                imagem = novos.get(campo, "")

                if (
                    imagem
                    and imagem != config.get(campo, "")
                ):
                    remover_imagem(imagem)

            flash(
                "Não foi possível salvar a aparência da loja.",
                "erro"
            )

            return render_template(
                "admin_personalizar.html",
                config=config
            )

        # Só remove as imagens antigas depois de salvar.
        for imagem_antiga in imagens_antigas:
            remover_imagem(imagem_antiga)

        flash(
            "Aparência da loja atualizada com sucesso!",
            "success"
        )

        return redirect(
            url_for("admin_personalizar")
        )

    return render_template(
        "admin_personalizar.html",
        config=config
    )



# =========================================================
# LOGIN DO CLIENTE
# =========================================================

@app.route("/cliente/login", methods=["GET", "POST"])
@limiter.limit("5 per minute", methods=["POST"])
def login_cliente():
    if cliente_logado():
        return redirect(url_for("index"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        senha = request.form.get("senha", "")

        if not email or not senha:
            flash("Informe seu e-mail e sua senha.", "erro")
            return render_template("login_cliente.html")

        try:
            # As funções de conta estão em banco_loja.py
            conta = banco_loja.buscar_cliente_por_email(email)

            if (
                conta is None
                or not check_password_hash(
                    conta["senha_hash"], senha
                )
            ):
                flash("E-mail ou senha inválidos.", "erro")
                return render_template("login_cliente.html")

            # Preserva o carrinho antes de renovar a sessão.
            carrinho = session.get("carrinho", [])

            session.clear()
            session["carrinho"] = carrinho
            session["cliente_id"] = conta["id_cliente"]
            session["cliente_nome"] = conta["nome_cliente"]
            session.permanent = True

            flash("Login realizado com sucesso!", "success")
            return redirect(url_for("index"))

        except Exception:
            app.logger.exception("Erro durante o login do cliente.")
            flash(
                "Não foi possível realizar o login. Tente novamente.",
                "erro"
            )

    return render_template("login_cliente.html")


@app.route("/cliente/logout", methods=["POST"])
def logout_cliente():
    if not cliente_logado():
        return redirect(url_for("login_cliente"))

    session.pop("cliente_id", None)
    session.pop("cliente_nome", None)

    flash("Você saiu da sua conta.", "success")
    return redirect(url_for("index"))


# =========================================================
# CADASTRO DA CONTA DO CLIENTE
# =========================================================

@app.route("/cliente/cadastro", methods=["GET", "POST"])
def cadastro_cliente():
    if cliente_logado():
        return redirect(url_for("index"))

    if request.method == "POST":
        nome = request.form.get("nome_cliente", "").strip()
        email = request.form.get("email", "").strip().lower()
        senha = request.form.get("senha", "")
        confirmar = request.form.get("confirmar_senha", "")

        # Remove pontos, traços, espaços e outros caracteres
        # não numéricos dos campos que devem conter apenas dígitos.
        cpf = somente_digitos(request.form.get("cpf", ""))
        telefone = somente_digitos(
            request.form.get("telefone", "")
        )
        cep = somente_digitos(request.form.get("cep", ""))
        endereco = request.form.get("endereco", "").strip()

        # Validação dos dados pessoais.
        validacoes = [
            validar_nomeCliente(nome),
            validar_telefone(telefone),
            validar_cpf(cpf),
            validar_cep(cep),
            validar_endereco(endereco)
        ]

        for valido, mensagem in validacoes:
            if not valido:
                flash(mensagem, "erro")
                return render_template("cadastro_cliente.html")

        # Validação do e-mail.
        valido, mensagem = validar_email(email)

        if not valido:
            flash(mensagem, "erro")
            return render_template("cadastro_cliente.html")

        # Validação da senha conforme validacoes.py.
        valido, mensagem = validar_senha(senha)

        if not valido:
            flash(mensagem, "erro")
            return render_template("cadastro_cliente.html")

        if senha != confirmar:
            flash("As senhas não coincidem.", "erro")
            return render_template("cadastro_cliente.html")

        try:
            banco_loja.cadastrar_cliente_com_conta(
                nome, telefone, cpf, cep, endereco, email,
                generate_password_hash(senha)
            )

        except banco_loja.CadastroDuplicado as erro:
            if erro.campo == "email":
                flash("Este e-mail já está cadastrado.", "erro")
            else:
                flash("Este CPF já possui uma conta. "
                      "Faça login ou use outro CPF.", "erro")
            return render_template("cadastro_cliente.html")

        except sqlite3.IntegrityError:
            flash("Não foi possível criar a conta. "
                  "Verifique se o CPF ou e-mail já está cadastrado.", "erro")
            return render_template("cadastro_cliente.html")

        except Exception:
            app.logger.exception("Erro ao cadastrar a conta do cliente.")
            flash("Ocorreu um erro ao criar a conta. Tente novamente.", "erro")
            return render_template("cadastro_cliente.html")
        return redirect(url_for("login_cliente"))

    return render_template("cadastro_cliente.html")


# =========================================================
# LOGIN DO ADMINISTRADOR
# =========================================================

@app.route("/admin/login", methods=["GET", "POST"])
@limiter.limit("5 per minute", methods=["POST"])
def login_admin():
    if administrador_logado():
        return redirect(url_for("admin_produtos"))

    if request.method == "POST":
        # Aceita os dois nomes de campo usados nos formulários.
        email = (
            request.form.get("email")
            or request.form.get("usuario")
            or ""
        ).strip().lower()

        senha = request.form.get("senha", "")

        if not email or not senha:
            flash(
                "Informe seu e-mail e sua senha.",
                "erro"
            )
            return render_template("login_admin.html")

        try:
            administrador = banco.buscar_administrador_por_email(
                email
            )

            if administrador is None:
                flash(
                    "E-mail ou senha inválidos.",
                    "erro"
                )
                return render_template("login_admin.html")

            senha_hash = administrador["senha_hash"]

            if not check_password_hash(senha_hash, senha):
                flash(
                    "E-mail ou senha inválidos.",
                    "erro"
                )
                return render_template("login_admin.html")

            # Cria uma nova sessão após autenticação válida.
            session.clear()
            session["admin_id"] = administrador["id_admin"]
            session["admin_nome"] = administrador["nome"]
            session.permanent = True

            flash(
                "Login administrativo realizado com sucesso!",
                "success"
            )

            return redirect(url_for("admin_produtos"))

        except Exception:
            app.logger.exception(
                "Erro durante a autenticação do administrador."
            )

            flash(
                "Não foi possível realizar o login. Verifique a configuração do sistema.",
                "erro"
            )

    return render_template("login_admin.html")


@app.route("/admin/logout", methods=["POST"])
def logout_admin():
    if not administrador_logado():
        return redirect(url_for("login_admin"))

    session.clear()

    flash("Sessão administrativa encerrada.", "success")
    return redirect(url_for("login_admin"))


def inicializar_administrador():
    email = os.environ.get("ADMIN_EMAIL", "").strip().lower()
    senha = os.environ.get("ADMIN_PASSWORD", "")
    nome = os.environ.get("ADMIN_NAME", "Administrador")

    if not email and not senha:
        app.logger.warning(
            "Administrador inicial não configurado no ambiente."
        )
        return

    if not email or not senha:
        raise RuntimeError(
            "Configure ADMIN_EMAIL e ADMIN_PASSWORD."
        )

    if len(senha) < 12:
        raise RuntimeError(
            "ADMIN_PASSWORD deve ter pelo menos 12 caracteres."
        )

    administrador_existente = banco.buscar_administrador_por_email(
        email
    )

    if administrador_existente:
        return

    criado = banco.criar_administrador_inicial(
        nome,
        email,
        generate_password_hash(senha)
    )

    if criado:
        app.logger.info(
            "Administrador inicial criado com sucesso."
        )
# =========================================================
# INICIALIZAÇÃO
# =========================================================

if __name__ == "__main__":
    banco.criar_banco()
    banco_loja.criar_tabela_contas_clientes()
    garantir_colunas_promocoes()
    inicializar_administrador()
    app.run(debug=False)
