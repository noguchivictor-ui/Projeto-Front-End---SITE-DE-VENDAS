from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    Response,
    jsonify,
    send_from_directory)

import tema
from flask import Response, jsonify

import banco
import banco_loja
import melhorias as melhorias_mod
import hmac
import pix
import pagamentos
import frete as calculo_frete
from urllib.parse import quote
from markupsafe import Markup
import qrsvg
import os
import uuid
import sqlite3
import math
import json
import hashlib
import secrets
import smtplib
import ssl
from email.message import EmailMessage

from functools import wraps
from werkzeug.security import (generate_password_hash,
                               check_password_hash)

from flask_wtf.csrf import CSRFProtect
from flask_wtf.csrf import CSRFError
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from datetime import timedelta, date

from werkzeug.utils import secure_filename

from validacoes import (validar_nomeCliente,
                        validar_nomeProduto,
                        validar_telefone,
                        validar_cep,
                        validar_endereco,
                        validar_preco,
                        validar_estoque,
                        validar_cpf,
                        validar_email,
                        validar_senha)

from dotenv import load_dotenv
load_dotenv()
import xml.etree.ElementTree as ET
from urllib.parse import quote

# =========================================================
# CONFIGURAÇÃO DO FLASK
# =========================================================

app = Flask(__name__)

limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[]
)

# ============================================================
# COMPROVANTES PIX - ARMAZENAMENTO PRIVADO
# ============================================================

PASTA_COMPROVANTES_PIX = os.path.join(app.instance_path, "comprovantes_pix")

os.makedirs(PASTA_COMPROVANTES_PIX, exist_ok=True)

TAMANHO_MAXIMO_COMPROVANTE = 5 * 1024 * 1024

EXTENSOES_COMPROVANTE = {".jpg", ".jpeg", ".png", ".webp", ".pdf"}

CHAVE_SECRETA = os.environ.get("FLASK_SECRET_KEY")

if not CHAVE_SECRETA:
    raise RuntimeError("Configure a variável de ambiente FLASK_SECRET_KEY "
                       "antes de iniciar a aplicação.")

app.config.update(SECRET_KEY=CHAVE_SECRETA,
                  SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=(os.environ.get("FLASK_ENVIRONMENT") == "production"),
                  PERMANENT_SESSION_LIFETIME=timedelta(minutes=30))

csrf = CSRFProtect(app)

@app.errorhandler(CSRFError)
def tratar_erro_csrf(erro):

    # Acontece quando a página ficou aberta e a sessão mudou
    #(por exemplo, login em outra aba). Em vez de mostrar um erro
    #técnico, avisa e volta para uma página segura.
    
    app.logger.warning("Erro CSRF: %s", erro.description)

    flash("A página ficou desatualizada. Tente novamente.", "erro")

    if request.path.startswith("/admin") or administrador_logado():
        return redirect(url_for("admin_produtos") if administrador_logado()
                        else url_for("login_admin"))

    return redirect(url_for("index"))

def renovar_sessao(manter=("carrinho",)):

    """Limpa a sessão (segurança no login), mas mantém o carrinho e o
    token CSRF. Sem manter o token CSRF, páginas abertas em outras
    abas passam a dar "CSRF tokens do not match"."""

    guardado = {chave: session[chave] for chave in (*manter, "csrf_token") if chave in session}

    session.clear()
    session.update(guardado)
    

@app.errorhandler(429)
def tratar_excesso_de_tentativas(erro):
    return (
        "Muitas tentativas em pouco tempo. "
        "Aguarde alguns minutos e tente novamente.",
        429
    )

# CONFIGURAÇÕES DE ARQUIVOS E BANCO DE DADOS
PASTA_IMAGENS = os.path.join(app.static_folder, "imagens")
os.makedirs(PASTA_IMAGENS, exist_ok=True)
EXTENSOES_PERMITIDAS = {".jpg", ".jpeg", ".png", ".webp"}
CAMINHO_BANCO = os.path.join(app.root_path, "loja.db")

# =========================================================
# CONFIGURAÇÕES DISPONÍVEIS NOS TEMPLATES
# =========================================================

@app.context_processor
def disponibilizar_configuracoes_loja():
    
    """Disponibiliza as configurações da loja em todos os templates."""
    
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
        app.logger.exception("Erro ao carregar as configurações da loja.")
        loja = banco.CONFIG_PADRAO.copy()

    return {"loja": loja, "somente_digitos": somente_digitos}

@app.context_processor
def injetar_carrinho():
    
    """Disponibiliza informações do carrinho e funções de preços."""

    return {"qtd_carrinho": sum(item.get("quantidade", 0) for item in session.get("carrinho", [])),
            "em_promocao": em_promocao, "preco_final": preco_final, "percentual_desconto": percentual_desconto}

@app.context_processor
def disponibilizar_categorias_loja():
    
    """Disponibiliza as categorias no menu da loja em todos os templates"""

    try:
        categorias_loja = banco.listar_categorias()
    except Exception:
        app.logger.exception("Erro ao carregar categorias da loja.")
        categorias_loja = []
    return {"categorias_loja": categorias_loja}

# =========================================================
# FUNÇÕES AUXILIARES
# =========================================================

def conectar_banco():
    conexao = sqlite3.connect(CAMINHO_BANCO, timeout=10)
    conexao.row_factory = sqlite3.Row
    conexao.execute("PRAGMA foreign_keys = ON")
    return conexao

def garantir_colunas_promocoes():
   
    """Cria as colunas de promoção caso ainda não existam."""

    conexao = conectar_banco()
    try:
        cursor = conexao.cursor()

        colunas = {coluna["name"] for coluna in cursor.execute("PRAGMA table_info(produtos)").fetchall()}
        if not colunas: raise sqlite3.OperationalError("A tabela produtos não foi encontrada.")

        if "preco_promocional" not in colunas:
            cursor.execute("""ALTER TABLE produtos ADD COLUMN preco_promocional REAL DEFAULT NULL""")

        if "mais_vendido" not in colunas:
            cursor.execute("""ALTER TABLE produtos ADD COLUMN mais_vendido INTEGER NOT NULL DEFAULT 0""")

        conexao.commit()
    except Exception:
        conexao.rollback()
        raise
    finally:
        conexao.close()

def somente_digitos(texto):
    return "".join(caractere for caractere in (texto or "") if caractere.isdigit())

def ler_quantidade(padrao=1):
    try:
        return int(request.form.get("quantidade", padrao))
    except (TypeError, ValueError):
        return 0

def em_promocao(produto):
    """
    Verifica se o produto possui preço promocional válido.
    """

    try:
        preco_normal = float(produto["preco"])
        preco_promocional = produto["preco_promocional"]
        return (preco_promocional is not None and 0 < float(preco_promocional) < preco_normal)
    except (KeyError, TypeError, ValueError, IndexError):
        return False

def preco_final(produto):
    """
    Retorna o menor preço válido entre:
    - preço normal;
    - promoção individual;
    - promoção geral.
    Não acumula descontos.
    """

    try:
        preco_normal = float(produto["preco"])
        if preco_normal <= 0:
            return 0.0

        precos = [preco_normal]

        # Promoção individual.
        try:
            preco_individual = produto["preco_promocional"]

            if preco_individual is not None:
                preco_individual = float(preco_individual)

                if 0 < preco_individual < preco_normal:
                    precos.append(preco_individual)

        except (KeyError, TypeError, ValueError, IndexError):
            pass

        # Promoção geral, respeitando período e exclusões.
        preco_geral = melhorias.preco_promocional_geral(produto)

        if preco_geral is not None:
            precos.append(float(preco_geral))

        return round(min(precos), 2)

    except (KeyError, TypeError, ValueError, IndexError):
        return 0.0

def percentual_desconto(produto):
    """
    Calcula o percentual de desconto de um produto.
    """

    if not em_promocao(produto):
        return 0

    try:
        preco_normal = float(produto["preco"])
        preco_promocional = float(produto["preco_promocional"])

        return round((1 - preco_promocional / preco_normal) * 100)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return 0

def montar_carrinho():
    """
    Devolve:
    (produtos_carrinho, valor_total, combos_carrinho)
    Calcula:
    - Preço promocional do produto
    - Adicional das opções selecionadas
    - Subtotal por quantidade
    - Estoque total por produto, mesmo com opções diferentes
    """

    produtos_carrinho = []
    combos_carrinho = []
    valor_total = 0.0
    carrinho_atualizado = []

    # Controla o estoque total utilizado por cada produto
    estoque_usado = {}

    for item in session.get("carrinho", []):
        if not isinstance(item, dict):
            continue

        # ==================================================
        # COMBOS
        # ==================================================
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

            try:
                estoque_combo = int(combo.get("max_unidades", 0))
            except (TypeError, ValueError):
                estoque_combo = 0

            quantidade = min(quantidade, estoque_combo)

            if quantidade <= 0:
                continue

            carrinho_atualizado.append({"tipo": "combo", "id_combo": id_combo, "quantidade": quantidade})

            indice_carrinho = len(carrinho_atualizado) - 1

            subtotal = round(float(combo["preco"]) * quantidade, 2)

            combos_carrinho.append({"combo": combo, "quantidade": quantidade, "subtotal": subtotal, "indice_carrinho": indice_carrinho})

            valor_total += subtotal
            continue

        # ==================================================
        # PRODUTOS
        # ==================================================
        try:
            id_produto = int(item["id_produto"])
            quantidade = int(item["quantidade"])
        except (KeyError, TypeError, ValueError):
            continue

        if quantidade <= 0:
            continue

        produto = banco.buscar_produto(id_produto)

        if produto is None or not produto["ativo"]:
            continue

        try:
            estoque = int(produto["estoque"] or 0)
        except (TypeError, ValueError):
            estoque = 0

        if estoque <= 0:
            continue

        # ==================================================
        # CONTROLE DE ESTOQUE TOTAL
        # ==================================================

        ja_utilizado = estoque_usado.get(id_produto, 0)
        estoque_restante = max(0, estoque - ja_utilizado)

        quantidade = min(quantidade, estoque_restante)

        if quantidade <= 0:
            continue

        # ==================================================
        # OPÇÕES ESCOLHIDAS
        # ==================================================

        ids_opcoes = item.get("opcoes_ids", [])

        if not isinstance(ids_opcoes, (list, tuple)):
            ids_opcoes = []

        try:
            opcoes_escolhidas = melhorias.obter_opcoes_selecionadas(id_produto,ids_opcoes)
        except (ValueError, TypeError):
            # Não permite manter no carrinho uma configuração
            # inválida ou que não respeita grupos obrigatórios.
            continue

        ids_opcoes_validos = sorted(int(op["id"]) for op in opcoes_escolhidas)

        adicional = sum(float(op.get("preco", 0) or 0) for op in opcoes_escolhidas)

        # ==================================================
        # SALVA O ITEM ATUALIZADO NA SESSÃO
        # ==================================================

        carrinho_atualizado.append({"tipo": "produto", "id_produto": id_produto, "quantidade": quantidade, "opcoes_ids": ids_opcoes_validos})

        indice_carrinho = len(carrinho_atualizado) - 1

        estoque_usado[id_produto] = (ja_utilizado + quantidade)

        # ==================================================
        # CÁLCULO DOS PREÇOS
        # ==================================================

        preco_unitario = round(float(preco_final(produto)) + adicional, 2)

        subtotal = round( preco_unitario * quantidade, 2)

        produtos_carrinho.append({"produto": produto,
                                  "quantidade": quantidade,
                                  "subtotal": subtotal,
                                  "preco_unitario": preco_unitario,
                                  "opcoes": opcoes_escolhidas,
                                  "adicional": round(adicional, 2),
                                  "indice_carrinho": indice_carrinho})

        valor_total += subtotal

    # Atualiza a sessão com os itens válidos

    session["carrinho"] = carrinho_atualizado
    session.modified = True
    return (produtos_carrinho, round(valor_total, 2), combos_carrinho)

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
            flash("Entre na sua conta de cliente para continuar.", "erro")

            return redirect(url_for("login_cliente"))

        return funcao(*args, **kwargs)

    return wrapper

def exigir_administrador(funcao):
    @wraps(funcao)
    def wrapper(*args, **kwargs):
        if not administrador_logado():
            flash("Faça login como administrador para acessar esta área.", "erro")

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

        # Configurações da loja
        config = banco.obter_config()

        loja = banco.CONFIG_PADRAO.copy()

        if config:
            loja.update(dict(config))

        # Produtos ativos
        produtos = banco.listar_produtos() or []

        produtos_ativos = [
            p for p in produtos
            if int(p["ativo"] or 0) == 1
        ]

        # Combos ativos
        combos = banco.listar_combos(apenas_ativos=True) or []

        # Produtos em promoção
        promocoes = [
            p for p in produtos_ativos
            if preco_final(p) < float(p["preco"] or 0)
        ]

        conexao = conectar_banco()

        try:
            # Mais vendidos
            try:
                mais_vendidos = conexao.execute("""
                    SELECT *
                    FROM produtos
                    WHERE ativo = 1
                    AND mais_vendido = 1
                    ORDER BY nome_produto
                """).fetchall()

            except sqlite3.OperationalError:
                app.logger.exception(
                    "Erro ao carregar os produtos mais vendidos."
                )
                mais_vendidos = []

            # Produtos em destaque
            try:
                destaques = conexao.execute("""
                    SELECT p.*
                    FROM produtos p
                    JOIN produtos_destaque d
                        ON d.produto_id = p.id_produto
                    WHERE p.ativo = 1
                    AND d.ativo = 1
                    ORDER BY p.nome_produto
                """).fetchall()

            except sqlite3.OperationalError:
                app.logger.exception(
                    "Erro ao carregar os produtos em destaque."
                )
                destaques = []

            # Banners ativos da página inicial
            try:
                banners_home = conexao.execute("""
                    SELECT *
                    FROM banners
                    WHERE ativo = 1
                    ORDER BY ordem, id
                """).fetchall()

            except sqlite3.OperationalError:
                app.logger.exception(
                    "Erro ao carregar os banners da página inicial."
                )
                banners_home = []

        finally:
            conexao.close()

        # Envia os dados para a página inicial
        return render_template(
            "loja_home.html",
            loja=loja,
            produto=produtos_ativos,
            produtos=produtos_ativos,
            combos=combos,
            promocoes=promocoes,
            mais_vendidos=mais_vendidos,
            destaques=destaques,
            banners_home=banners_home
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
            mais_vendidos=[],
            destaques=[],
            banners_home=[]
        )

# =========================================================
# ADMINISTRAÇÃO - PRODUTOS
# =========================================================

@app.route("/produtos/cadastrar", methods=["GET", "POST"])
@exigir_administrador
def cadastrar_produtos():
    categorias = banco.listar_categorias()

    if request.method == "POST":
        nome_produto = request.form.get("nome_produto", "").strip()
        descricao = request.form.get("descricao", "").strip()
        preco_formulario = request.form.get("preco", "")
        estoque_formulario = request.form.get("estoque", "")

        # Verificar se o produto possui opções
        tem_opcoes = request.form.get("tem_opcoes", "nao")

        if tem_opcoes not in ("sim", "nao"):
            flash("Seleção de opções inválida.", "erro")
            return render_template("cadastrar_produtos.html", categorias=categorias)

        # VALIDAR NOME
        valido, mensagem = validar_nomeProduto(nome_produto)

        if not valido:
            flash(mensagem, "erro")
            return render_template("cadastrar_produtos.html", categorias=categorias)

        # VALIDAR PREÇO
        valido, mensagem = validar_preco(preco_formulario)

        if not valido:
            flash(mensagem, "erro")
            return render_template("cadastrar_produtos.html", categorias=categorias)

        # VALIDAR ESTOQUE
        valido, mensagem = validar_estoque(estoque_formulario)

        if not valido:
            flash(mensagem, "erro")
            return render_template("cadastrar_produtos.html", categorias=categorias)

        # CATEGORIA
        categoria_texto = request.form.get("categoria_id", "").strip()

        try:
            categoria_id = (int(categoria_texto) if categoria_texto else None)

            if (categoria_id is not None and banco.buscar_categoria(categoria_id) is None):
                raise ValueError("A categoria selecionada não existe.")

            preco = normalizar_preco(preco_formulario)
            estoque = int(estoque_formulario)

            # ==========================================
            # FOTOS DO PRODUTO
            # ==========================================

            arquivos_imagens = [arquivo for arquivo in request.files.getlist("imagens") if arquivo and arquivo.filename]

            try:
                indice_principal = int(request.form.get( "imagem_principal_indice", "0"))
            except (TypeError, ValueError):
                raise ValueError("A seleção da foto principal é inválida.")

            if arquivos_imagens:

                if not 0 <= indice_principal < len(arquivos_imagens):
                    raise ValueError("Selecione uma foto principal válida.")

                arquivo_principal = arquivos_imagens[indice_principal]

                nome_imagem = salvar_imagem(arquivo_principal)

                if not nome_imagem:
                    raise ValueError("Não foi possível salvar a foto principal.")

                imagens_secundarias = [
                    arquivo
                    for indice, arquivo in enumerate(arquivos_imagens)
                    if indice != indice_principal
                ]

            else:
                nome_imagem = None
                imagens_secundarias = []

        except ValueError as erro:
            flash(str(erro), "erro")
            return render_template(
                "cadastrar_produtos.html",
                categorias=categorias
            )

        # CADASTRAR PRODUTO
        id_novo_produto = banco.adicionar_produto(
            nome_produto,
            descricao,
            preco,
            estoque,
            nome_imagem,
            categoria_id
        )

        try:
            melhorias.salvar_imagens_produto(
                id_novo_produto,
                imagens_secundarias
            )

            # SALVAR OPÇÕES SOMENTE SE O ADMIN ESCOLHER SIM
            if tem_opcoes == "sim":

                melhorias.criar_grupos_opcoes(
                    id_novo_produto,
                    request.form.get("opcoes_json", "[]")
                )

        except ValueError as erro:
            app.logger.warning(
                "Erro ao cadastrar dados do produto %s: %s",
                id_novo_produto,
                erro
            )

            flash(
                f"Produto cadastrado, mas houve um problema nas opções ou imagens: {erro}",
                "erro"
            )

            return redirect(
                url_for("admin_produtos")
            )

        flash(
            "Produto cadastrado com sucesso!",
            "success"
        )

        return redirect(
            url_for("admin_produtos")
        )

    return render_template(
        "cadastrar_produtos.html",
        categorias=categorias
    )



@app.route(
    "/produtos/editar/<int:id_produtos>",
    methods=["GET", "POST"]
)
@exigir_administrador
def editar_produto(id_produtos):

    next_url = request.args.get("next") or request.form.get("next")

    if (
        not next_url
        or not next_url.startswith("/")
        or next_url.startswith("//")
    ):
        next_url = url_for("admin_produtos")

    categorias = banco.listar_categorias()
    produto = banco.buscar_produto(id_produtos)

    if produto is None:
        flash("Produto não encontrado!", "erro")
        return redirect(url_for("admin_produtos"))

    def render_edicao():
        return render_template(
            "editar_produto.html",
            produto=produto,
            categorias=categorias,
            grupos_opcoes=melhorias.listar_grupos_opcoes(id_produtos),
            imagens_adicionais=melhorias.listar_imagens_produto(id_produtos),
            next_url=next_url
        )

    if request.method == "POST":

        nome_produto = request.form.get(
            "nome_produto", ""
        ).strip()

        descricao = request.form.get(
            "descricao", ""
        ).strip()

        preco_formulario = request.form.get("preco", "")
        estoque_formulario = request.form.get("estoque", "")

        tem_opcoes = request.form.get("tem_opcoes", "nao")

        if tem_opcoes not in ("sim", "nao"):
            flash("Seleção de opções inválida.", "erro")
            return render_edicao()

        # VALIDAR NOME
        valido, mensagem = validar_nomeProduto(nome_produto)

        if not valido:
            flash(mensagem, "erro")
            return render_edicao()

        # VALIDAR PREÇO
        valido, mensagem = validar_preco(preco_formulario)

        if not valido:
            flash(mensagem, "erro")
            return render_edicao()

        # VALIDAR ESTOQUE
        valido, mensagem = validar_estoque(estoque_formulario)

        if not valido:
            flash(mensagem, "erro")
            return render_edicao()

        categoria_texto = request.form.get(
            "categoria_id", ""
        ).strip()

        try:
            categoria_id = (
                int(categoria_texto)
                if categoria_texto
                else None
            )

            if (
                categoria_id is not None
                and banco.buscar_categoria(categoria_id) is None
            ):
                raise ValueError(
                    "A categoria selecionada não existe."
                )

            preco = normalizar_preco(preco_formulario)
            estoque = int(estoque_formulario)

            nova_imagem = salvar_imagem(
                request.files.get("imagem")
            )

            # Validar opções antes de atualizar o produto
            if tem_opcoes == "sim":
                melhorias.validar_grupos_opcoes(
                    request.form.get("opcoes_json", "[]")
                )

        except ValueError as erro:
            flash(str(erro), "erro")
            return render_edicao()

        nome_imagem = produto["imagem"]

        if nova_imagem:
            nome_imagem = nova_imagem

        # ATUALIZAR PRODUTO
        banco.atualizar_produto(
            id_produtos,
            nome_produto,
            descricao,
            preco,
            estoque,
            nome_imagem,
            categoria_id
        )

        try:
            # SALVAR GALERIA DE IMAGENS
            melhorias.salvar_imagens_produto(
                id_produtos,
                request.files.getlist("imagens")
            )

            # ATUALIZAR OPÇÕES
            if tem_opcoes == "sim":
                melhorias.substituir_grupos_opcoes(
                    id_produtos,
                    request.form.get("opcoes_json", "[]")
                )

            else:
                melhorias.substituir_grupos_opcoes(
                    id_produtos,
                    "[]"
                )

        except ValueError as erro:
            app.logger.warning(
                "Erro ao atualizar produto %s: %s",
                id_produtos,
                erro
            )

            flash(
                f"Produto atualizado, mas houve um problema nas opções ou imagens: {erro}",
                "erro"
            )

            return redirect(
                url_for(
                    "editar_produto",
                    id_produtos=id_produtos,
                    next=next_url
                )
            )

        if nova_imagem and produto["imagem"]:
            remover_imagem(produto["imagem"])

        flash("Produto atualizado com sucesso!", "success")

        return redirect(next_url)

    return render_edicao()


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
    if "arquivado" in produto.keys() and produto["arquivado"]:
        flash("Este produto foi arquivado por possuir histórico. Ele não pode ser reativado.", "erro")
        return redirect(url_for("admin_produtos", filtro="arquivados"))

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

    resultado = banco.excluir_produto(id_produto)
    if resultado == "arquivado":
        flash("Este produto já aparece em pedidos ou combos. Foi arquivado e não será mais vendido; o histórico foi preservado.", "success")
    elif resultado == "excluido":
        if produto["imagem"]:
            remover_imagem(produto["imagem"])
        flash("Produto excluído com sucesso!", "success")
    else:
        flash("Produto não encontrado.", "erro")

    return redirect(
        url_for("admin_produtos")
    )


# =========================================================
# ADMINISTRAÇÃO - CLIENTES
# =========================================================

@app.route("/clientes")
@exigir_administrador
def clientes():
    q = request.args.get("q", "").strip()
    filtro_cliente = request.args.get("filtro", "todos")
    pagina = max(1, request.args.get("pagina", 1, type=int))
    por_pagina = 15
    lista_clientes, total = banco.listar_clientes_paginado(
        q=q, filtro=filtro_cliente, limite=por_pagina,
        offset=(pagina - 1) * por_pagina
    )
    paginas = max(1, math.ceil(total / por_pagina))
    pagina = min(pagina, paginas)
    if total and request.args.get("pagina", 1, type=int) != pagina:
        lista_clientes, total = banco.listar_clientes_paginado(
            q=q, filtro=filtro_cliente, limite=por_pagina,
            offset=(pagina - 1) * por_pagina
        )
    faixa_paginas = range(max(1, pagina - 2), min(paginas, pagina + 2) + 1)
    return render_template(
        "clientes.html", clientes=lista_clientes, pagina=pagina,
        paginas=paginas, total=total, q=q, filtro_cliente=filtro_cliente,
        faixa_paginas=faixa_paginas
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
        email = request.form.get("email", "").strip().lower()

        validacoes = [
            validar_nomeCliente(nome_cliente),
            validar_telefone(telefone),
            validar_cpf(cpf),
            validar_cep(cep),
            validar_endereco(endereco)
        ]

        if email:
            validacoes.append(validar_email(email))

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
            endereco,
            email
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

    resultado = banco.excluir_cliente(id_cliente)
    if resultado == "possui_pedidos":
        flash("Este cliente possui pedidos vinculados. Para preservar o histórico e os dados de entrega, não é possível excluí-lo.", "erro")
    elif resultado == "excluido":
        flash("Cliente excluído com sucesso!", "success")
    else:
        flash("Cliente não encontrado.", "erro")

    return redirect(
        url_for("clientes")
    )


# =========================================================
# ADMINISTRAÇÃO - PEDIDOS
# =========================================================

@app.route("/pedido")
@exigir_administrador
def pedido():
    periodo = request.args.get("periodo", "todos")
    status = request.args.get("status", "").strip()
    busca = request.args.get("q", "").strip()
    data_ini = request.args.get("data_ini", "").strip()
    data_fim = request.args.get("data_fim", "").strip()

    hoje = date.today()
    dias_do_periodo = {"7": 7, "30": 30, "90": 90, "365": 365}

    inicio = None
    fim = None

    if periodo == "hoje":
        inicio = fim = hoje.isoformat()

    elif periodo in dias_do_periodo:
        inicio = (
            hoje - timedelta(days=dias_do_periodo[periodo])
        ).isoformat()
        fim = hoje.isoformat()

    elif periodo == "personalizado":
        # Só aceita datas válidas no formato aaaa-mm-dd.
        for nome, valor in (("ini", data_ini), ("fim", data_fim)):
            try:
                if valor:
                    date.fromisoformat(valor)
            except ValueError:
                if nome == "ini":
                    data_ini = ""
                else:
                    data_fim = ""

        inicio = data_ini or None
        fim = data_fim or None

    else:
        periodo = "todos"

    pagina = max(1, request.args.get("pagina", 1, type=int))
    por_pagina = 15
    lista_pedidos, total_pedidos = banco.listar_pedidos_paginado(
        data_inicio=inicio, data_fim=fim, status=status or None,
        busca=busca or None, limite=por_pagina,
        offset=(pagina - 1) * por_pagina
    )
    paginas = max(1, math.ceil(total_pedidos / por_pagina))
    pagina = min(pagina, paginas)
    if total_pedidos and request.args.get("pagina", 1, type=int) != pagina:
        lista_pedidos, total_pedidos = banco.listar_pedidos_paginado(
            data_inicio=inicio, data_fim=fim, status=status or None,
            busca=busca or None, limite=por_pagina,
            offset=(pagina - 1) * por_pagina
        )
    faixa_paginas = range(max(1, pagina - 2), min(paginas, pagina + 2) + 1)
    itens_por_pedido = banco.resumo_itens_pedidos(
        p["id_pedido"] for p in lista_pedidos
    )

    return render_template(
        "pedido.html",
        pedido=lista_pedidos,
        itens_por_pedido=itens_por_pedido,
        pagina=pagina, paginas=paginas, total=total_pedidos,
        filtros={
            "periodo": periodo,
            "status": status,
            "q": busca,
            "data_ini": data_ini,
            "data_fim": data_fim,
        },
        filtrado=bool(
            inicio or fim or status or busca
        ),
        faixa_paginas=faixa_paginas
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

    itens_pedido = [
        dict(item)
        for item in itens_pedido
    ]

    for item in itens_pedido:
        try:
            item["opcoes_personalizadas"] = json.loads(
                item.get("personalizacao") or "[]"
            )
        except (TypeError, ValueError):
            item["opcoes_personalizadas"] = []

    comprovante = banco_loja.buscar_comprovante_pagamento(
        id_pedido
    )

    # DEBUG: verificar os dados recebidos
    print("STATUS DO PEDIDO:", pedido_encontrado["status"])
    print(
        "DADOS DO COMPROVANTE:",
        dict(comprovante) if comprovante else None
    )

    return render_template(
        "visualizar_pedido.html",
        pedido=pedido_encontrado,
        itens_pedido=itens_pedido,
        comprovante=comprovante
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

    if status not in STATUS_PEDIDO:
        flash("Status inválido.", "erro")
        return redirect(
            url_for(
                "visualizar_pedido",
                id_pedido=id_pedido
            )
        )

    # ========================================================
    # IMPEDIR PAGAMENTO DIRETO PELO SELECT
    # ========================================================

    if status == "Pago":

        flash(
            "Para marcar o pedido como pago, utilize a confirmação do comprovante Pix.",
            "erro"
        )

        return redirect(
            url_for(
                "visualizar_pedido",
                id_pedido=id_pedido
            )
        )

    # ========================================================
    # IMPEDIR ALTERAÇÃO MANUAL PARA AGUARDANDO CONFIRMAÇÃO
    # Esse status é definido pelo envio do comprovante.
    # ========================================================

    if status == banco_loja.STATUS_AGUARDANDO:

        flash(
            "O status Aguardando confirmação é definido automaticamente após o envio do comprovante.",
            "erro"
        )

        return redirect(
            url_for(
                "visualizar_pedido",
                id_pedido=id_pedido
            )
        )

    # ========================================================
    # ATUALIZAR OUTROS STATUS NORMALMENTE
    # ========================================================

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


STATUS_PEDIDO = (
    "Pendente",
    "Aguardando confirmação",
    "Pago",
    "Em andamento",
    "Enviado",
    "Entregue",
    "Cancelado",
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

    resultado_frete = frete_para_cep(cep_do_cliente_logado())

    return render_template(
        "loja_carrinho.html",
        produtos_carrinho=produtos_carrinho,
        combos_carrinho=combos_carrinho,
        valor_total=valor_total,
        valor_frete=resultado_frete["valor"],
        frete_info=resultado_frete,
        total_com_frete=round(valor_total + resultado_frete["valor"], 2)
    )




@app.route(
    "/carrinho/adicionar/<int:id_produto>",
    methods=["POST"]
)
def adicionar_carrinho(id_produto):

    # ========================================================
    # IDENTIFICAR AJAX
    # ========================================================

    ajax = (
        request.headers.get("X-Requested-With")
        == "XMLHttpRequest"
    )

    def erro_adicionar(mensagem, status=400, destino="produtos"):

        if ajax:
            return jsonify({
                "sucesso": False,
                "mensagem": mensagem
            }), status

        flash(mensagem, "erro")

        return redirect(url_for(destino))

    # ========================================================
    # BUSCAR PRODUTO
    # ========================================================

    produto = banco.buscar_produto(id_produto)

    if produto is None:
        return erro_adicionar(
            "Produto não encontrado!",
            404
        )

    if not produto["ativo"]:
        return erro_adicionar(
            "Este produto não está disponível."
        )

    try:
        estoque = int(produto["estoque"] or 0)
    except (TypeError, ValueError):
        estoque = 0

    if estoque <= 0:
        return erro_adicionar(
            "Este produto está esgotado."
        )

    # ========================================================
    # VALIDAR QUANTIDADE
    # ========================================================

    quantidade = ler_quantidade()

    if quantidade <= 0:
        return erro_adicionar(
            "A quantidade deve ser maior que zero."
        )

    # ========================================================
    # LER OPÇÕES SELECIONADAS
    # ========================================================

    ids_opcoes_recebidos = []

    for chave in request.form:

        if chave.startswith("opcao_"):

            ids_opcoes_recebidos.extend(
                request.form.getlist(chave)
            )

    # ========================================================
    # VALIDAR OPÇÕES NO BANCO DE DADOS
    # ========================================================

    try:

        opcoes_escolhidas = melhorias.obter_opcoes_selecionadas(
            id_produto,
            ids_opcoes_recebidos
        )

    except ValueError as erro:

        if ajax:
            return jsonify({
                "sucesso": False,
                "mensagem": str(erro)
            }), 400

        flash(str(erro), "erro")

        return redirect(
            url_for(
                "melhorias.produto_detalhe",
                produto_id=id_produto
            )
        )

    ids_opcoes = sorted(
        int(opcao["id"])
        for opcao in opcoes_escolhidas
    )

    # ========================================================
    # PREPARAR CARRINHO
    # ========================================================

    carrinho_atual = session.get("carrinho", [])

    if not isinstance(carrinho_atual, list):
        carrinho_atual = []

    quantidade_total_produto = 0
    item_existente = None

    # ========================================================
    # VERIFICAR QUANTIDADE TOTAL E OPÇÕES IGUAIS
    # ========================================================

    for item in carrinho_atual:

        if not isinstance(item, dict):
            continue

        if item.get("tipo", "produto") != "produto":
            continue

        try:

            mesmo_produto = (
                int(item.get("id_produto", -1))
                == id_produto
            )

            quantidade_existente = int(
                item.get("quantidade", 0)
            )

            opcoes_existentes = sorted(
                int(x)
                for x in item.get("opcoes_ids", [])
            )

        except (TypeError, ValueError):
            continue

        if not mesmo_produto:
            continue

        # Soma todas as quantidades do mesmo produto,
        # mesmo que tenham opções diferentes.
        quantidade_total_produto += quantidade_existente

        # Procura uma linha com as mesmas opções.
        if opcoes_existentes == ids_opcoes:
            item_existente = item

    # ========================================================
    # VALIDAR ESTOQUE TOTAL
    # ========================================================

    if quantidade_total_produto + quantidade > estoque:

        return erro_adicionar(
            "A quantidade solicitada ultrapassa o estoque disponível."
        )

    # ========================================================
    # ADICIONAR OU ATUALIZAR ITEM
    # ========================================================

    if item_existente is not None:

        item_existente["quantidade"] = (
            int(item_existente.get("quantidade", 0))
            + quantidade
        )

    else:

        carrinho_atual.append({
            "tipo": "produto",
            "id_produto": id_produto,
            "quantidade": quantidade,
            "opcoes_ids": ids_opcoes
        })

    # ========================================================
    # SALVAR CARRINHO
    # ========================================================

    session["carrinho"] = carrinho_atual
    session.modified = True

    # ========================================================
    # RESPOSTA AJAX
    # ========================================================

    if ajax:

        quantidade_carrinho = sum(
            int(item.get("quantidade", 0))
            for item in carrinho_atual
            if isinstance(item, dict)
        )

        return jsonify({
            "sucesso": True,
            "mensagem": "Produto adicionado ao carrinho!",
            "quantidade_carrinho": quantidade_carrinho,
            "url_carrinho": url_for("carrinho")
        })

    # ========================================================
    # FORMULÁRIO NORMAL
    # ========================================================

    flash(
        "Produto adicionado ao carrinho!",
        "success"
    )

    return redirect(url_for("carrinho"))



@app.route(
    "/carrinho/remover/<int:indice_carrinho>",
    methods=["POST"]
)
def remover_carrinho(indice_carrinho):

    carrinho_atual = session.get("carrinho", [])

    if not isinstance(carrinho_atual, list):
        carrinho_atual = []

    if (
        indice_carrinho < 0
        or indice_carrinho >= len(carrinho_atual)
    ):
        flash("Item não encontrado no carrinho.", "erro")
        return redirect(url_for("carrinho"))

    item = carrinho_atual[indice_carrinho]

    if not isinstance(item, dict) or item.get("tipo", "produto") != "produto":
        flash("Item inválido.", "erro")
        return redirect(url_for("carrinho"))

    carrinho_atual.pop(indice_carrinho)

    session["carrinho"] = carrinho_atual
    session.modified = True

    flash("Produto removido do carrinho.", "success")

    return redirect(url_for("carrinho"))

@app.route(
    "/carrinho/alterar/<int:indice_carrinho>",
    methods=["POST"]
)
def alterar_quantidade_carrinho(indice_carrinho):

    carrinho_atual = session.get("carrinho", [])

    if not isinstance(carrinho_atual, list):
        carrinho_atual = []

    if (
        indice_carrinho < 0
        or indice_carrinho >= len(carrinho_atual)
    ):
        flash("Item não encontrado no carrinho.", "erro")
        return redirect(url_for("carrinho"))

    item_alvo = carrinho_atual[indice_carrinho]

    if (
        not isinstance(item_alvo, dict)
        or item_alvo.get("tipo", "produto") != "produto"
    ):
        flash("Item inválido.", "erro")
        return redirect(url_for("carrinho"))

    try:
        id_produto = int(item_alvo["id_produto"])
    except (KeyError, TypeError, ValueError):
        flash("Produto inválido.", "erro")
        return redirect(url_for("carrinho"))

    nova_quantidade = ler_quantidade()

    produto = banco.buscar_produto(id_produto)

    if produto is None or not produto["ativo"]:
        flash("Produto não encontrado ou indisponível.", "erro")
        return redirect(url_for("carrinho"))

    if nova_quantidade <= 0:
        flash(
            "A quantidade mínima é 1. Para retirar o item, use Remover.",
            "erro"
        )
        return redirect(url_for("carrinho"))

    try:
        estoque = int(produto["estoque"] or 0)
    except (TypeError, ValueError):
        estoque = 0

    if estoque <= 0:
        flash("Este produto está esgotado.", "erro")
        return redirect(url_for("carrinho"))

    # Soma as quantidades das outras configurações
    # do mesmo produto, sem contar a linha que será alterada.
    quantidade_outros_itens = 0

    for indice, item in enumerate(carrinho_atual):

        if indice == indice_carrinho:
            continue

        if not isinstance(item, dict):
            continue

        if item.get("tipo", "produto") != "produto":
            continue

        try:
            outro_id = int(item.get("id_produto", -1))
            outra_quantidade = int(item.get("quantidade", 0))
        except (TypeError, ValueError):
            continue

        if outro_id == id_produto and outra_quantidade > 0:
            quantidade_outros_itens += outra_quantidade

    if quantidade_outros_itens + nova_quantidade > estoque:
        quantidade_disponivel = max(
            0,
            estoque - quantidade_outros_itens
        )

        flash(
            f"Estoque insuficiente. Você pode adicionar "
            f"no máximo {quantidade_disponivel} unidade(s) "
            f"nesta configuração.",
            "erro"
        )
        return redirect(url_for("carrinho"))

    item_alvo["quantidade"] = nova_quantidade

    session["carrinho"] = carrinho_atual
    session.modified = True

    flash("Quantidade atualizada.", "success")

    return redirect(url_for("carrinho"))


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

def obter_frete_fixo():
    """Frete padrão (usado quando não há faixa para a distância)."""
    return calculo_frete._frete_fixo(banco.obter_config())


def frete_para_cep(cep):
    """Calcula o frete ou retorna zero quando o cálculo está desativado."""
    config = banco.obter_config()
    if str(config.get("frete_ativo", "0")) != "1":
        return {"valor": 0.0, "distancia_km": 0, "motivo": "Entrega com frete grátis"}
    return calculo_frete.calcular_frete(config, cep)


def cep_do_cliente_logado():
    """CEP salvo no cadastro do cliente logado (ou vazio)."""
    id_cliente = session.get("cliente_id")
    if not id_cliente:
        return ""
    conexao = conectar_banco()
    try:
        linha = conexao.execute(
            "SELECT cep FROM clientes WHERE id_cliente = ?", (id_cliente,)
        ).fetchone()
    finally:
        conexao.close()
    return somente_digitos(linha["cep"]) if linha and linha["cep"] else ""



def dados_do_cliente_logado():
    """Retorna os dados cadastrados do cliente logado."""
    id_cliente = session.get("cliente_id")

    if not id_cliente:
        return None

    conexao = conectar_banco()

    try:
        cliente = conexao.execute("""
            SELECT
                c.nome_cliente,
                c.cpf,
                c.telefone,
                cc.email,
                c.cep,
                c.endereco
            FROM clientes c
            LEFT JOIN contas_clientes cc
                ON cc.cliente_id = c.id_cliente
            WHERE c.id_cliente = ?
        """, (id_cliente,)).fetchone()

        if not cliente:
            return None

        return {
            "nome_cliente": cliente["nome_cliente"] or "",
            "cpf": cliente["cpf"] or "",
            "telefone": cliente["telefone"] or "",
            "email": cliente["email"] or "",
            "cep": cliente["cep"] or "",
            "endereco": cliente["endereco"] or "",
            "forma_pagamento": "pix"
        }

    finally:
        conexao.close()


@app.route("/frete/calcular")
@limiter.limit("30 per minute")
def frete_calcular():

    cep = somente_digitos(request.args.get("cep"))

    frete_ativo = (
        str(banco.obter_config().get("frete_ativo", "0")) == "1"
    )

    # --------------------------------------------------
    # FRETE DESATIVADO: ENTREGA GRÁTIS
    # --------------------------------------------------

    if not frete_ativo:
        _, total, _ = montar_carrinho()

        return jsonify({
            "ok": True,
            "frete": 0.0,
            "distancia_km": 0,
            "motivo": "Entrega com frete grátis",
            "total": round(total, 2)
        })

    # --------------------------------------------------
    # FRETE ATIVADO: CALCULAR PELO CEP
    # --------------------------------------------------

    if len(cep) != 8:
        return jsonify({
            "ok": False,
            "mensagem": "CEP incompleto."
        }), 400

    _, valor_total, _ = montar_carrinho()

    resultado = frete_para_cep(cep)

    valor_frete = round(
        float(resultado["valor"]),
        2
    )

    return jsonify({
        "ok": True,
        "frete": valor_frete,
        "distancia_km": resultado["distancia_km"],
        "motivo": resultado["motivo"],
        "total": round(valor_total + valor_frete, 2)
    })


@app.route("/checkout")
def checkout():

    produtos_carrinho, valor_total, combos_carrinho = montar_carrinho()

    if not produtos_carrinho and not combos_carrinho:
        flash("Seu carrinho está vazio.", "erro")
        return redirect(url_for("carrinho"))

    config_frete = banco.obter_config()

    dados = dados_do_cliente_logado()

    cep_salvo = (
        somente_digitos(dados["cep"])
        if dados else ""
    )

    if str(config_frete.get("frete_ativo", "0")) == "1" and len(cep_salvo) == 8:
        resultado_frete = frete_para_cep(cep_salvo)
        valor_frete = round(float(resultado_frete["valor"]), 2)

    elif str(config_frete.get("frete_ativo", "0")) == "1":
        resultado_frete = {
            "valor": 0.0,
            "distancia_km": None,
            "motivo": "Aguardando CEP"
        }
        valor_frete = 0.0

    else:
        resultado_frete = {
            "valor": 0.0,
            "distancia_km": 0,
            "motivo": "Entrega com frete grátis"
        }
        valor_frete = 0.0

    total_com_frete = round(valor_total + valor_frete, 2)

    return render_template(
        "loja_checkout.html",
        produtos_carrinho=produtos_carrinho,
        combos_carrinho=combos_carrinho,
        valor_total=valor_total,
        valor_frete=valor_frete,
        frete_info=resultado_frete,
        total_com_frete=total_com_frete,
        dados=dados
    )



@app.route("/pedido/criar", methods=["POST"])
def criar_pedido():

    produtos_carrinho, valor_total, combos_carrinho = montar_carrinho()

    if not produtos_carrinho and not combos_carrinho:
        flash("Seu carrinho está vazio.", "erro")
        return redirect(url_for("carrinho"))

    config = banco.obter_config()

    frete_ativo = str(
        config.get("frete_ativo", "0")
    ) == "1"

    whatsapp = somente_digitos(
        config.get("pix_whatsapp") or ""
    )

    whatsapp_ativo = (
        str(config.get("pix_whatsapp_ativo", "1")) == "1"
        and bool(whatsapp)
    )

    forma_pagamento = request.form.get(
        "forma_pagamento", "pix"
    ).strip().lower()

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
        ).strip(),

        "email": request.form.get(
            "email", ""
        ).strip().lower(),

        "forma_pagamento": forma_pagamento
    }

    def formatar_brl(valor):
        return f"{float(valor or 0):,.2f}".replace(
            ",", "X"
        ).replace(".", ",").replace("X", ".")

    def voltar_ao_checkout(mensagem):

        flash(mensagem, "erro")

        if frete_ativo and len(dados["cep"]) == 8:
            resultado = frete_para_cep(dados["cep"])
            valor_frete_checkout = float(resultado["valor"])

        elif frete_ativo:
            resultado = {
                "valor": 0.0,
                "motivo": "Aguardando CEP"
            }
            valor_frete_checkout = 0.0

        else:
            resultado = {"valor": 0.0}
            valor_frete_checkout = 0.0

        return render_template(
            "loja_checkout.html",
            produtos_carrinho=produtos_carrinho,
            combos_carrinho=combos_carrinho,
            valor_total=valor_total,
            valor_frete=round(valor_frete_checkout, 2),
            frete_info=resultado,
            total_com_frete=round(
                valor_total + valor_frete_checkout,
                2
            ),
            dados=dados
        )

    # Validar forma de pagamento.
    if forma_pagamento not in ("pix", "whatsapp"):
        return voltar_ao_checkout(
            "Selecione uma forma de pagamento."
        )

    # Verificar se o WhatsApp está habilitado.
    if forma_pagamento == "whatsapp" and not whatsapp_ativo:
        return voltar_ao_checkout(
            "O pagamento pelo WhatsApp não está disponível no momento."
        )

    # Validar dados do cliente.
    validacoes = [
        validar_nomeCliente(dados["nome_cliente"]),
        validar_telefone(dados["telefone"]),
        validar_cpf(dados["cpf"]),
        validar_email(dados["email"]),
        validar_cep(dados["cep"]),
        validar_endereco(dados["endereco"])
    ]

    for valido, mensagem in validacoes:
        if not valido:
            return voltar_ao_checkout(mensagem)

    # Calcular frete.
    if frete_ativo:
        valor_frete = round(
            float(frete_para_cep(dados["cep"])["valor"]),
            2
        )
    else:
        valor_frete = 0.0

    total_final = round(
        valor_total + valor_frete,
        2
    )

    # Preparar produtos do pedido.
    itens = [
        (
            item["produto"]["id_produto"],
            item["quantidade"],
            item.get("adicional", 0),
            json.dumps(
                [
                    {
                        "grupo": op["grupo_nome"],
                        "nome": op["nome"],
                        "preco": op["preco"]
                    }
                    for op in item.get("opcoes", [])
                ],
                ensure_ascii=False
            )
        )
        for item in produtos_carrinho
    ]

    try:
        # Criar pedido no banco de dados.
        id_pedido = banco_loja.finalizar_compra(
            dados,
            itens,
            [
                (
                    c["combo"]["id_combo"],
                    c["quantidade"]
                )
                for c in combos_carrinho
            ],
            valor_frete=valor_frete
        )

    except ValueError as erro:
        return voltar_ao_checkout(str(erro))

    except Exception:
        app.logger.exception("Erro ao criar pedido.")

        return voltar_ao_checkout(
            "Não foi possível concluir o pedido. Tente novamente."
        )

    # Limpar carrinho somente depois de salvar o pedido.
    session["carrinho"] = []
    session.modified = True

    # Fluxo de pagamento via Pix.
    if forma_pagamento == "pix":

        flash(
            "Pedido realizado! Falta só o pagamento via Pix.",
            "success"
        )

        return redirect(
            url_for(
                "pagamento_pix",
                id_pedido=id_pedido,
                cpf=dados["cpf"]
            )
        )

    # Preparar mensagem para WhatsApp.
    linhas_produtos = []

    for item in produtos_carrinho:
        nome = item["produto"]["nome_produto"]
        quantidade = item["quantidade"]
        subtotal = item["subtotal"]

        linhas_produtos.append(
            f"- {quantidade}x {nome}: R$ {formatar_brl(subtotal)}"
        )

    for item in combos_carrinho:
        nome = item["combo"]["nome"]
        quantidade = item["quantidade"]
        subtotal = item["subtotal"]

        linhas_produtos.append(
            f"- {quantidade}x Combo {nome}: R$ {formatar_brl(subtotal)}"
        )

    mensagem = (
        f"Olá! Gostaria de falar sobre o pedido #{id_pedido}.\n\n"
        f"*Dados do pedido:*\n"
        f"{chr(10).join(linhas_produtos)}\n\n"
        f"Subtotal: R$ {formatar_brl(valor_total)}\n"
        f"Frete: R$ {formatar_brl(valor_frete)}\n"
        f"*Total: R$ {formatar_brl(total_final)}*\n\n"
        f"*Dados do cliente:*\n"
        f"Nome: {dados['nome_cliente']}\n"
        f"Telefone: {dados['telefone']}\n"
        f"E-mail: {dados['email']}\n"
        f"CEP: {dados['cep']}\n"
        f"Endereço: {dados['endereco']}\n\n"
        f"Gostaria de combinar o pagamento deste pedido."
    )

    url_whatsapp = (
        f"https://wa.me/{whatsapp}"
        f"?text={quote(mensagem)}"
    )

    return redirect(url_whatsapp)

# ============================================================
# VALIDAR ARQUIVO DO COMPROVANTE PIX
# ============================================================

def validar_arquivo_comprovante(arquivo):

    if not arquivo or not arquivo.filename:
        return None, "Selecione um comprovante."

    nome_seguro = secure_filename(arquivo.filename)
    extensao = os.path.splitext(nome_seguro)[1].lower()

    if extensao not in EXTENSOES_COMPROVANTE:
        return None, "Formato inválido. Envie JPG, JPEG, PNG, WEBP ou PDF."

    conteudo = arquivo.stream.read(
        TAMANHO_MAXIMO_COMPROVANTE + 1
    )

    if not conteudo:
        return None, "O arquivo enviado está vazio."

    if len(conteudo) > TAMANHO_MAXIMO_COMPROVANTE:
        return None, "O comprovante deve ter no máximo 5 MB."

    # Verifica a assinatura real do arquivo.
    valido = False

    if extensao in (".jpg", ".jpeg"):
        valido = conteudo.startswith(b"\xff\xd8\xff")

    elif extensao == ".png":
        valido = conteudo.startswith(
            b"\x89PNG\r\n\x1a\n"
        )

    elif extensao == ".webp":
        valido = (
            conteudo[:4] == b"RIFF"
            and conteudo[8:12] == b"WEBP"
        )

    elif extensao == ".pdf":
        valido = conteudo.startswith(b"%PDF-")

    if not valido:
        return None, "O conteúdo do arquivo não corresponde ao formato informado."

    return {
        "extensao": extensao,
        "conteudo": conteudo
    }, None


# ============================================================
# PÁGINA DE PAGAMENTO PIX
# ============================================================


@app.route("/pedido/<int:id_pedido>/pagamento")
def pagamento_pix(id_pedido):

    cpf = somente_digitos(request.args.get("cpf"))

    pedido_encontrado = banco_loja.buscar_pedido_do_cliente(
        id_pedido,
        cpf
    )

    if pedido_encontrado is None:
        flash(
            "Pedido não encontrado. Consulte pelo seu CPF.",
            "erro"
        )
        return redirect(url_for("meus_pedidos"))

    status = pedido_encontrado["status"]

    if status == "Pago":
        return redirect(
            url_for(
                "pedido_confirmado",
                id_pedido=id_pedido,
                cpf=cpf
            )
        )

    if status not in (
        "Pendente",
        banco_loja.STATUS_AGUARDANDO
    ):
        flash(
            "Este pedido não está aguardando pagamento.",
            "erro"
        )
        return redirect(url_for("meus_pedidos"))

    config = banco.obter_config()

    whatsapp = somente_digitos(
        config.get("pix_whatsapp") or ""
    )

    whatsapp_ativo = (
        config.get("pix_whatsapp_ativo", "1") == "1"
        and bool(whatsapp)
    )

    try:
        valor_pix = round(
            float(pedido_encontrado["valor_total"]),
            2
        )
    except (TypeError, ValueError):
        app.logger.exception(
            "Valor inválido no pedido %s.",
            id_pedido
        )
        flash(
            "Não foi possível identificar o valor do pedido.",
            "erro"
        )
        return redirect(url_for("meus_pedidos"))

    if valor_pix <= 0:
        flash("O valor do pedido é inválido.", "erro")
        return redirect(url_for("meus_pedidos"))

    # Conferência automática (provedores com API): se já pagou, confirma.
    if config.get("pix_provedor") in (
        "mercadopago", "asaas"
    ):
        if pagamentos.conferir_e_confirmar(config, id_pedido):
            return redirect(url_for(
                "pedido_confirmado", id_pedido=id_pedido, cpf=cpf
            ))

    try:
        url_webhook = _url_webhook(config)
    except Exception:
        url_webhook = None

    cobranca = pagamentos.obter_ou_criar_cobranca(
        config,
        id_pedido,
        valor_pix,
        {
            "cpf": cpf,
            "nome": _chave(pedido_encontrado, "nome_cliente"),
            "email": _chave(pedido_encontrado, "email_entrega"),
            "id": _chave(pedido_encontrado, "cliente_id"),
        },
        url_webhook,
    )

    codigo_pix = cobranca["copia_cola"]
    qr_png = None

    if codigo_pix:
        if cobranca["qr_base64"]:
            qr_png = cobranca["qr_base64"]
        else:
            try:
                qr_png = qrsvg.gerar_png(codigo_pix)
            except Exception:
                app.logger.exception("Falha ao gerar o QR Code.")

    comprovante = banco_loja.buscar_comprovante_pagamento(
        id_pedido
    )

    aguardando = (
        status == banco_loja.STATUS_AGUARDANDO
        and comprovante is not None
        and bool(comprovante["comprovante_pagamento"])
    )

    return render_template(
        "loja_pagamento_pix.html",
        pedido=pedido_encontrado,
        codigo_pix=codigo_pix,
        qr_png=qr_png,
        aguardando=aguardando,
        comprovante=comprovante,
        cpf=cpf,
        whatsapp=whatsapp,
        whatsapp_ativo=whatsapp_ativo,
        modo_pix=cobranca["modo"],
        aviso_pix=cobranca["aviso"]
    )


def _chave(linha, nome):
    try:
        return linha[nome]
    except (KeyError, IndexError, TypeError):
        return None


def _url_webhook(config):
    token = config.get("pix_webhook_token")
    provedor = config.get("pix_provedor")
    if not token or provedor not in ("mercadopago", "asaas"):
        return None
    url = url_for("webhook_pagamento", provedor=provedor,
                  token=token, _external=True)
    return url if url.startswith("https://") else None


@app.route("/webhooks/pagamento/<provedor>/<token>", methods=["POST"])
@csrf.exempt
@limiter.exempt
def webhook_pagamento(provedor, token):
    """
    Notificação do provedor. NUNCA confiamos no corpo: só usamos para descobrir
    qual cobrança consultar e reconfirmamos direto na API do provedor.
    """
    config = banco.obter_config()
    esperado = config.get("pix_webhook_token") or ""

    if (
        not esperado
        or not hmac.compare_digest(esperado, token)
        or provedor != config.get("pix_provedor")
    ):
        return "", 404

    dados = request.get_json(silent=True) or {}
    id_externo = None

    if provedor == "mercadopago":
        id_externo = (dados.get("data") or {}).get("id") or request.args.get("data.id")
    elif provedor == "asaas":
        id_externo = (dados.get("payment") or {}).get("id")

    if id_externo:
        cobranca = pagamentos.buscar_cobranca_externa(provedor, id_externo)
        if cobranca is not None:
            pagamentos.conferir_e_confirmar(config, cobranca["id_pedido"])

    return "", 200


# ============================================================
# UPLOAD DO COMPROVANTE PIX PELO CLIENTE
# ============================================================

@app.route(
    "/pedido/<int:id_pedido>/pagamento/comprovante",
    methods=["POST"]
)
@limiter.limit("10 per minute")
def enviar_comprovante_pix(id_pedido):

    cpf = somente_digitos(
        request.form.get("cpf")
    )

    if not cpf:
        flash("CPF não informado.", "erro")
        return redirect(url_for("meus_pedidos"))

    pedido_encontrado = banco_loja.buscar_pedido_do_cliente(
        id_pedido,
        cpf
    )

    if pedido_encontrado is None:
        flash("Pedido não encontrado.", "erro")
        return redirect(url_for("meus_pedidos"))

    status = pedido_encontrado["status"]
    config = banco.obter_config()

    whatsapp = somente_digitos(
        config.get("pix_whatsapp") or ""
    )

    whatsapp_ativo = (
        config.get("pix_whatsapp_ativo", "1") == "1"
        and bool(whatsapp)
    )

    if whatsapp_ativo:
        flash(
            "O envio de comprovantes deve ser feito pelo WhatsApp.",
            "erro"
        )

        return redirect(
            url_for(
                "pagamento_pix",
                id_pedido=id_pedido,
                cpf=cpf
            )
        )

    if status == "Pago":
        flash("Este pedido já foi pago.", "success")
        return redirect(
            url_for(
                "pedido_confirmado",
                id_pedido=id_pedido,
                cpf=cpf
            )
        )

    if status not in (
        "Pendente",
        banco_loja.STATUS_AGUARDANDO
    ):
        flash(
            "Este pedido não está aguardando pagamento.",
            "erro"
        )
        return redirect(url_for("meus_pedidos"))

    arquivo = request.files.get("comprovante")

    dados_arquivo, erro = validar_arquivo_comprovante(
        arquivo
    )

    if erro:
        flash(erro, "erro")
        return redirect(
            url_for(
                "pagamento_pix",
                id_pedido=id_pedido,
                cpf=cpf
            )
        )

    # Guarda o nome anterior para apagar somente depois
    # que o novo comprovante for registrado no banco.
    comprovante_anterior = banco_loja.buscar_comprovante_pagamento(
        id_pedido
    )

    nome_anterior = None

    if comprovante_anterior:
        nome_anterior = comprovante_anterior["comprovante_pagamento"]

    # Nome aleatório: nunca utiliza o nome original do cliente.
    nome_arquivo = (
        uuid.uuid4().hex
        + dados_arquivo["extensao"]
    )

    caminho_arquivo = os.path.join(
        PASTA_COMPROVANTES_PIX,
        nome_arquivo
    )

    try:
        with open(caminho_arquivo, "wb") as destino:
            destino.write(dados_arquivo["conteudo"])

        banco_loja.registrar_comprovante_pagamento(
            id_pedido,
            nome_arquivo
        )

    except ValueError as erro:
        if os.path.exists(caminho_arquivo):
            os.remove(caminho_arquivo)

        flash(str(erro), "erro")

        return redirect(
            url_for(
                "pagamento_pix",
                id_pedido=id_pedido,
                cpf=cpf
            )
        )

    except Exception:
        if os.path.exists(caminho_arquivo):
            os.remove(caminho_arquivo)

        app.logger.exception(
            "Erro ao registrar comprovante do pedido %s.",
            id_pedido
        )

        flash(
            "Não foi possível enviar o comprovante. Tente novamente.",
            "erro"
        )

        return redirect(
            url_for(
                "pagamento_pix",
                id_pedido=id_pedido,
                cpf=cpf
            )
        )

    # Apaga o arquivo anterior somente depois do sucesso no banco.
    if nome_anterior and nome_anterior != nome_arquivo:
        if os.path.basename(nome_anterior) == nome_anterior:
            caminho_anterior = os.path.join(
                PASTA_COMPROVANTES_PIX,
                nome_anterior
            )

            if os.path.isfile(caminho_anterior):
                os.remove(caminho_anterior)

    flash(
        "Comprovante enviado! Aguarde a confirmação da loja.",
        "success"
    )

    return redirect(
        url_for(
            "pagamento_pix",
            id_pedido=id_pedido,
            cpf=cpf
        )
    )


# ============================================================
# CONSULTAR STATUS DO PAGAMENTO
# ============================================================

@app.route("/pedido/<int:id_pedido>/pagamento/status")
@limiter.limit("60 per minute")
def status_pagamento_pix(id_pedido):

    cpf = somente_digitos(
        request.args.get("cpf")
    )

    if not cpf:
        return jsonify({
            "ok": False,
            "mensagem": "CPF não informado."
        }), 400

    pedido_encontrado = banco_loja.buscar_pedido_do_cliente(
        id_pedido,
        cpf
    )

    if pedido_encontrado is None:
        return jsonify({
            "ok": False,
            "mensagem": "Pedido não encontrado."
        }), 404

    if pedido_encontrado["status"] != "Pago":
        _cfg = banco.obter_config()
        if _cfg.get("pix_provedor") in ("mercadopago", "asaas"):
            if pagamentos.conferir_e_confirmar(_cfg, id_pedido):
                pedido_encontrado = banco_loja.buscar_pedido_do_cliente(
                    id_pedido, cpf
                )

    return jsonify({
        "ok": True,
        "status": pedido_encontrado["status"] or "Pendente",
        "valor_total": float(
            pedido_encontrado["valor_total"] or 0
        )
    })


# ============================================================
# ADMINISTRADOR - CONFIRMAR PAGAMENTO
# ============================================================


@app.route(
    "/admin/pedido/<int:id_pedido>/confirmar-pagamento",
    methods=["POST"]
)
@exigir_administrador
def confirmar_pagamento_pedido(id_pedido):

    config = banco.obter_config()

    whatsapp = somente_digitos(
        config.get("pix_whatsapp") or ""
    )

    whatsapp_ativo = (
        config.get("pix_whatsapp_ativo", "1") == "1"
        and bool(whatsapp)
    )

    try:
        confirmado = banco_loja.confirmar_pagamento_admin(
            id_pedido,
            permitir_sem_comprovante=whatsapp_ativo
        )

        if confirmado:
            flash(
                f"Pagamento do pedido #{id_pedido} confirmado.",
                "success"
            )
        else:
            flash(
                "Este pagamento já foi confirmado.",
                "info"
            )

    except ValueError as erro:
        flash(str(erro), "erro")

    except Exception:
        app.logger.exception(
            "Erro ao confirmar pagamento do pedido %s.",
            id_pedido
        )

        flash(
            "Ocorreu um erro ao confirmar o pagamento.",
            "erro"
        )

    return redirect(
        request.referrer or url_for("pedido")
    )



# ============================================================
# ADMINISTRADOR - REJEITAR COMPROVANTE
# ============================================================

@app.route(
    "/admin/pedido/<int:id_pedido>/rejeitar-comprovante",
    methods=["POST"]
)
@exigir_administrador
def rejeitar_comprovante_pix(id_pedido):

    try:
        nome_arquivo = banco_loja.rejeitar_comprovante_pagamento(
            id_pedido
        )

        if nome_arquivo:
            if os.path.basename(nome_arquivo) == nome_arquivo:
                caminho = os.path.join(
                    PASTA_COMPROVANTES_PIX,
                    nome_arquivo
                )

                if os.path.isfile(caminho):
                    os.remove(caminho)

            flash(
                f"Comprovante do pedido #{id_pedido} rejeitado. O cliente poderá enviar outro.",
                "success"
            )
        else:
            flash(
                "Não existe comprovante aguardando revisão.",
                "erro"
            )

    except Exception:
        app.logger.exception(
            "Erro ao rejeitar comprovante do pedido %s.",
            id_pedido
        )
        flash(
            "Não foi possível rejeitar o comprovante.",
            "erro"
        )

    return redirect(
        request.referrer or url_for("pedido")
    )


# ============================================================
# ADMINISTRADOR - VISUALIZAR COMPROVANTE
# ============================================================

@app.route(
    "/admin/pedido/<int:id_pedido>/comprovante"
)
@exigir_administrador
def visualizar_comprovante_pix(id_pedido):

    comprovante = banco_loja.buscar_comprovante_pagamento(
        id_pedido
    )

    if not comprovante:
        flash("Comprovante não encontrado.", "erro")
        return redirect(
            url_for(
                "visualizar_pedido",
                id_pedido=id_pedido
            )
        )

    nome_arquivo = comprovante["comprovante_pagamento"]

    if not nome_arquivo or os.path.basename(nome_arquivo) != nome_arquivo:
        flash("Arquivo de comprovante inválido.", "erro")
        return redirect(
            url_for(
                "visualizar_pedido",
                id_pedido=id_pedido
            )
        )

    caminho = os.path.join(
        PASTA_COMPROVANTES_PIX,
        nome_arquivo
    )

    if not os.path.isfile(caminho):
        flash("O arquivo do comprovante não foi encontrado.", "erro")
        return redirect(
            url_for(
                "visualizar_pedido",
                id_pedido=id_pedido
            )
        )

    return send_from_directory(
        PASTA_COMPROVANTES_PIX,
        nome_arquivo,
        as_attachment=False
    )

@app.route("/pedido/<int:id_pedido>/confirmado")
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
        return redirect(url_for("meus_pedidos"))

    status = pedido_encontrado["status"]

    # Se ainda está aguardando pagamento, retorna para o Pix.
    if status in (
        "Pendente",
        banco_loja.STATUS_AGUARDANDO
    ):
        return redirect(
            url_for(
                "pagamento_pix",
                id_pedido=id_pedido,
                cpf=cpf
            )
        )

    # Outros status diferentes de Pago não devem entrar
    # na página de confirmação de pagamento.
    if status != "Pago":
        flash(
            "Consulte o andamento do seu pedido.",
            "info"
        )
        return redirect(url_for("meus_pedidos"))

    itens_pedido = banco_loja.listar_itens_com_nome(
        id_pedido
    )

    return render_template(
        "loja_pedido_confirmado.html",
        pedido=pedido_encontrado,
        itens_pedido=itens_pedido
    )

@app.route("/meus-pedidos")
@exigir_cliente
def meus_pedidos():
    cliente_id = session.get("cliente_id")

    conexao = conectar_banco()

    try:
        cliente = conexao.execute("""
            SELECT cpf
            FROM clientes
            WHERE id_cliente = ?
        """, (cliente_id,)).fetchone()
    finally:
        conexao.close()

    if cliente is None:
        session.pop("cliente_id", None)
        flash("Não foi possível localizar sua conta. Entre novamente.", "erro")
        return redirect(url_for("login_cliente"))

    cpf = cliente["cpf"]
    pedidos = banco_loja.listar_pedidos_por_cpf(cpf)

    return render_template(
    "loja_meus_pedidos.html",
    pedidos=pedidos,
    cpf=cpf
    ) 

# =========================================================
# IMAGENS
# =========================================================


def salvar_imagem(arquivo):
    if not arquivo or not arquivo.filename:
        return None

    # ====================================================
    # VALIDAR EXTENSÃO
    # ====================================================

    nome_seguro = secure_filename(
        arquivo.filename
    )

    extensao = os.path.splitext(
        nome_seguro
    )[1].lower()

    extensoes_permitidas = {
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
        ".svg"
    }

    if extensao not in extensoes_permitidas:
        raise ValueError(
            "Escolha uma imagem JPG, JPEG, PNG, WEBP ou SVG."
        )

    # ====================================================
    # LER ARQUIVO E VALIDAR TAMANHO
    # ====================================================

    conteudo = arquivo.read()

    limite_bytes = 5 * 1024 * 1024

    if not conteudo:
        raise ValueError(
            "O arquivo selecionado está vazio."
        )

    if len(conteudo) > limite_bytes:
        raise ValueError(
            "A imagem deve ter no máximo 5 MB."
        )

    # ====================================================
    # VALIDAR SVG
    # ====================================================

    if extensao == ".svg":

        try:
            texto_svg = conteudo.decode("utf-8-sig")

            # Bloquear declarações que podem permitir
            # entidades externas ou conteúdo perigoso.

            texto_min = texto_svg.lower()

            if (
                "<!doctype" in texto_min
                or "<!entity" in texto_min
            ):
                raise ValueError(
                    "O SVG contém conteúdo não permitido."
                )

            raiz = ET.fromstring(texto_svg)

            nome_raiz = raiz.tag.split("}")[-1].lower()

            if nome_raiz != "svg":
                raise ValueError(
                    "O arquivo selecionado não é um SVG válido."
                )

            elementos_proibidos = {
                "script",
                "foreignobject",
                "iframe",
                "object",
                "embed"
            }

            for elemento in raiz.iter():

                nome_elemento = (
                    elemento.tag.split("}")[-1].lower()
                )

                if nome_elemento in elementos_proibidos:
                    raise ValueError(
                        "O SVG contém elementos não permitidos."
                    )

                for atributo, valor in elemento.attrib.items():

                    nome_atributo = (
                        atributo.split("}")[-1].lower()
                    )

                    valor_min = valor.strip().lower()

                    # Bloquear eventos JavaScript.
                    if nome_atributo.startswith("on"):
                        raise ValueError(
                            "O SVG contém código não permitido."
                        )

                    # Bloquear referências externas.
                    if nome_atributo in (
                        "href",
                        "src"
                    ):
                        if (
                            valor_min
                            and not valor_min.startswith("#")
                        ):
                            raise ValueError(
                                "O SVG não pode carregar arquivos externos."
                            )

                    # Bloquear CSS perigoso.
                    if any(perigo in valor_min for perigo in (
                        "javascript:",
                        "expression(",
                        "@import",
                        "url(",
                    )):
                        raise ValueError(
                            "O SVG contém conteúdo não permitido."
                        )

        except ValueError:
            raise

        except (
            UnicodeDecodeError,
            ET.ParseError
        ):
            raise ValueError(
                "O arquivo SVG está inválido ou corrompido."
            )

    # ====================================================
    # GERAR NOME ALEATÓRIO
    # ====================================================

    nome_imagem = uuid.uuid4().hex + extensao

    caminho = os.path.join(
        PASTA_IMAGENS,
        nome_imagem
    )

    # ====================================================
    # SALVAR ARQUIVO
    # ====================================================

    try:
        with open(caminho, "wb") as destino:
            destino.write(conteudo)

    except OSError:
        raise ValueError(
            "Não foi possível salvar a imagem."
        )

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

    # Quando uma categoria é escolhida no menu da loja,
    # exibe apenas os produtos associados a ela.
    categoria_id = request.args.get("categoria_id", type=int)

    if categoria_id is not None:
        lista_produtos = [
            produto
            for produto in lista_produtos
            if produto["categoria_id"] == categoria_id
        ]

        # Combos não têm categoria associada.
        combos = []

    busca = request.args.get(
        "q", ""
    ).strip().lower()

    if busca:
        lista_produtos = [
            produto
            for produto in lista_produtos
            if busca in (produto["nome_produto"] or "").lower()
            or busca in (produto["descricao"] or "").lower()
        ]

    try:
        preco_min = float(request.args.get("preco_min", "") or 0)
    except ValueError:
        preco_min = 0
    try:
        preco_max = float(request.args.get("preco_max", "") or 0)
    except ValueError:
        preco_max = 0
    if preco_min > 0:
        lista_produtos = [p for p in lista_produtos if preco_final(p) >= preco_min]
    if preco_max > 0:
        lista_produtos = [p for p in lista_produtos if preco_final(p) <= preco_max]
    ordenacao = request.args.get("ordenar", "recentes")
    if ordenacao == "preco_menor": lista_produtos.sort(key=lambda p: preco_final(p))
    elif ordenacao == "preco_maior": lista_produtos.sort(key=lambda p: preco_final(p), reverse=True)
    elif ordenacao == "popularidade": lista_produtos.sort(key=lambda p: int(p["mais_vendido"] or 0), reverse=True)
    # A consulta original já retorna os lançamentos primeiro (ID decrescente).

    if busca:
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
        combos=combos,
        ordenacao=ordenacao,
        preco_min=request.args.get("preco_min", ""),
        preco_max=request.args.get("preco_max", "")
    )

@app.route("/api/produtos/favoritos-validos")
def produtos_favoritos_validos():
    ids = banco.obter_ids_produtos_favoritos_validos()

    return jsonify({
        "ids": ids
    })

# =========================================================
# GERENCIAMENTO DE COMBOS
# =========================================================
@app.route("/combo/<int:id_combo>")
def combo_detalhe(id_combo):

    combo = como_dicionario(
        banco.buscar_combo(id_combo)
    )

    if combo is None:
        flash(
            "Combo não encontrado.",
            "erro"
        )

        return redirect(url_for("index"))

    imagens = melhorias_mod.listar_imagens_combo(
        id_combo
    )

    return render_template(
        "melhorias_combo.html",
        combo=combo,
        imagens=imagens
    )

@app.route("/admin/combos")
@exigir_administrador
def admin_listar_combos():
    pagina = max(1, request.args.get("pagina", 1, type=int))
    por_pagina = 12
    lista_combos, total = banco.listar_combos_paginado(
        apenas_ativos=False, limite=por_pagina,
        offset=(pagina - 1) * por_pagina
    )
    paginas = max(1, math.ceil(total / por_pagina))
    pagina = min(pagina, paginas)
    if total and request.args.get("pagina", 1, type=int) != pagina:
        lista_combos, total = banco.listar_combos_paginado(
            apenas_ativos=False, limite=por_pagina,
            offset=(pagina - 1) * por_pagina
        )
    faixa_paginas = range(max(1, pagina - 2), min(paginas, pagina + 2) + 1)
    return render_template(
        "admin_combos.html", combos=lista_combos,
        pagina=pagina, paginas=paginas, total=total,
        faixa_paginas=faixa_paginas
    )


@app.route(
    "/admin/combos/novo",
    methods=["GET", "POST"]
)
@exigir_administrador
def admin_cadastrar_combo():
    produtos_cadastrados = banco.listar_produtos() or []
    imagens = []

    if request.method == "POST":
        nome = request.form.get(
            "nome", ""
        ).strip()

        descricao = request.form.get(
            "descricao", ""
        ).strip()

        if not nome:
            flash("Informe o nome do combo.", "erro")
            return render_template(
                "admin_combo_form.html",
                combo=None,
                produtos=produtos_cadastrados,
                imagens=imagens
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
            flash("Informe um preço válido.", "erro")
            return render_template(
                "admin_combo_form.html",
                combo=None,
                produtos=produtos_cadastrados,
                imagens=imagens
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
                    produtos=produtos_cadastrados,
                    imagens=imagens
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
                        produtos=produtos_cadastrados,
                        imagens=imagens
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
                produtos=produtos_cadastrados,
                imagens=imagens
            )

        arquivo = request.files.get("imagem")

        try:
            imagem = salvar_imagem(arquivo)

            id_combo = banco.adicionar_combo(
                nome,
                descricao,
                preco,
                imagem,
                itens
            )

            melhorias_mod.salvar_imagens_combo(
                id_combo,
                request.files.getlist("imagens_adicionais")
            )

        except (ValueError, sqlite3.Error, OSError) as erro:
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
                produtos=produtos_cadastrados,
                imagens=imagens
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
        produtos=produtos_cadastrados,
        imagens=imagens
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
        return redirect(
            url_for("admin_listar_combos")
        )

    produtos_cadastrados = banco.listar_produtos() or []

    imagens = melhorias_mod.listar_imagens_combo(
        id_combo
    )

    if request.method == "POST":
        nome = request.form.get(
            "nome", ""
        ).strip()

        descricao = request.form.get(
            "descricao", ""
        ).strip()

        if not nome:
            flash("Informe o nome do combo.", "erro")
            return render_template(
                "admin_combo_form.html",
                combo=combo,
                produtos=produtos_cadastrados,
                imagens=imagens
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
            flash("Informe um preço válido.", "erro")
            return render_template(
                "admin_combo_form.html",
                combo=combo,
                produtos=produtos_cadastrados,
                imagens=imagens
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
                    produtos=produtos_cadastrados,
                    imagens=imagens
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
                        produtos=produtos_cadastrados,
                        imagens=imagens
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
                produtos=produtos_cadastrados,
                imagens=imagens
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

            melhorias_mod.salvar_imagens_combo(
                id_combo,
                request.files.getlist("imagens_adicionais")
            )

            if (
                imagem_atual
                and imagem != imagem_atual
            ):
                remover_imagem(imagem_atual)

        except (ValueError, sqlite3.Error, OSError) as erro:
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
                produtos=produtos_cadastrados,
                imagens=imagens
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
        produtos=produtos_cadastrados,
        imagens=imagens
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

    # Buscar as imagens antes de excluir o combo.
    imagens = melhorias_mod.listar_imagens_combo(
        id_combo
    )

    resultado = banco.excluir_combo(id_combo)

    if resultado == "arquivado":

        flash(
            "Este combo já aparece em pedidos. Foi inativado para preservar o histórico.",
            "success"
        )

    elif resultado == "excluido":

        # Remover a imagem principal.
        if combo.get("imagem"):
            remover_imagem(combo["imagem"])

        # Remover os arquivos das imagens adicionais.
        for imagem in imagens:
            melhorias_mod.excluir_imagem_combo_arquivo(
                imagem["arquivo"]
            )

        flash(
            "Combo excluído com sucesso!",
            "success"
        )

    else:

        flash(
            "Combo não encontrado.",
            "erro"
        )

    return redirect(
        url_for("admin_listar_combos")
    )


# =========================================================
# ADMINISTRAÇÃO - PROMOÇÕES
# =========================================================


@app.route("/admin/promocoes", methods=["GET", "POST"])
@exigir_administrador
def admin_promocoes():
    try:
        garantir_colunas_promocoes()

        conexao = conectar_banco()

        try:
            cursor = conexao.cursor()

            if request.method == "POST":

                acao = request.form.get("acao", "").strip()

                id_produto = request.form.get(
                    "id_produto", type=int
                )

                if not id_produto:
                    flash("Selecione um produto.", "erro")
                    return redirect(url_for("admin_promocoes"))

                produto = cursor.execute("""
                    SELECT id_produto, nome_produto, preco,
                           preco_promocional, mais_vendido
                    FROM produtos
                    WHERE id_produto = ?
                """, (id_produto,)).fetchone()

                if not produto:
                    flash("Produto não encontrado.", "erro")
                    return redirect(url_for("admin_promocoes"))

                # ADICIONAR PROMOÇÃO
                if acao == "adicionar_promocao":

                    valor = request.form.get(
                        "preco_promocional", ""
                    ).strip()

                    try:
                        preco_promocional = float(
                            valor.replace(",", ".")
                        )
                    except (ValueError, AttributeError):
                        flash("Informe um preço promocional válido.", "erro")
                        return redirect(url_for("admin_promocoes"))

                    preco_normal = float(produto["preco"] or 0)

                    if (
                        preco_promocional <= 0
                        or preco_promocional >= preco_normal
                    ):
                        flash(
                            "O preço promocional deve ser maior que zero "
                            "e menor que o preço normal.",
                            "erro"
                        )
                        return redirect(url_for("admin_promocoes"))

                    cursor.execute("""
                        UPDATE produtos
                        SET preco_promocional = ?
                        WHERE id_produto = ?
                    """, (preco_promocional, id_produto))

                    conexao.commit()

                    flash(
                        "Produto adicionado às promoções!",
                        "success"
                    )

                # REMOVER PROMOÇÃO
                elif acao == "remover_promocao":

                    cursor.execute("""
                        UPDATE produtos
                        SET preco_promocional = NULL
                        WHERE id_produto = ?
                    """, (id_produto,))

                    conexao.commit()

                    flash(
                        "Promoção removida com sucesso!",
                        "success"
                    )

                # ADICIONAR AOS MAIS VENDIDOS
                elif acao == "adicionar_mais_vendido":

                    cursor.execute("""
                        UPDATE produtos
                        SET mais_vendido = 1
                        WHERE id_produto = ?
                    """, (id_produto,))

                    conexao.commit()

                    flash(
                        "Produto adicionado aos mais vendidos!",
                        "success"
                    )

                # REMOVER DOS MAIS VENDIDOS
                elif acao == "remover_mais_vendido":

                    cursor.execute("""
                        UPDATE produtos
                        SET mais_vendido = 0
                        WHERE id_produto = ?
                    """, (id_produto,))

                    conexao.commit()

                    flash(
                        "Produto removido dos mais vendidos!",
                        "success"
                    )

                else:
                    flash("Ação inválida.", "erro")

                return redirect(url_for("admin_promocoes"))

            # Todos os produtos
            produtos_db = cursor.execute("""
                SELECT *
                FROM produtos
                ORDER BY nome_produto
            """).fetchall()

            # Produtos com promoção
            produtos_promocao = cursor.execute("""
                SELECT *
                FROM produtos
                WHERE preco_promocional IS NOT NULL
                  AND preco_promocional > 0
                  AND preco_promocional < preco
                ORDER BY nome_produto
            """).fetchall()

            # Produtos mais vendidos
            produtos_mais_vendidos = cursor.execute("""
                SELECT *
                FROM produtos
                WHERE mais_vendido = 1
                ORDER BY nome_produto
            """).fetchall()

            return render_template(
                "promocoes.html",
                produto=produtos_db,
                produtos_promocao=produtos_promocao,
                produtos_mais_vendidos=produtos_mais_vendidos,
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

        return redirect(url_for("admin_produtos"))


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

        # ====================================================
        # NOME DA LOJA
        # ====================================================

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
                config=config,
                paletas=tema.PALETAS
            )

        # ====================================================
        # PROPORÇÃO DO LOGOTIPO (COMPATIBILIDADE)
        # ====================================================

        proporcao = request.form.get(
            "logo_proporcao", "quadrado"
        )

        if proporcao not in banco.PROPORCOES_LOGO:
            flash(
                "Selecione uma proporção válida para o logotipo.",
                "erro"
            )
            return render_template(
                "admin_personalizar.html",
                config=config,
                paletas=tema.PALETAS
            )

        # ====================================================
        # CONFIGURAÇÕES DO LOGOTIPO
        # ====================================================

        logo_formato = request.form.get(
            "logo_formato", "quadrado"
        )

        if logo_formato not in (
            "quadrado",
            "arredondado",
            "circular"
        ):
            logo_formato = "quadrado"

        logo_layout = request.form.get(
            "logo_layout", "horizontal"
        )

        if logo_layout not in (
            "horizontal",
            "vertical",
            "somente_logo"
        ):
            logo_layout = "horizontal"

        logo_ajuste = request.form.get(
            "logo_ajuste", "contain"
        )

        if logo_ajuste not in (
            "contain",
            "cover"
        ):
            logo_ajuste = "contain"

        try:
            logo_tamanho = int(
                request.form.get(
                    "logo_tamanho", "100"
                )
            )
        except (ValueError, TypeError):
            logo_tamanho = 100

        logo_tamanho = max(
            40,
            min(logo_tamanho, 200)
        )

        logo_borda = (
            "1"
            if request.form.get("logo_borda")
            else "0"
        )

        try:
            logo_borda_espessura = int(
                request.form.get(
                    "logo_borda_espessura", "0"
                )
            )
        except (ValueError, TypeError):
            logo_borda_espessura = 0

        logo_borda_espessura = max(
            0,
            min(logo_borda_espessura, 8)
        )

        logo_borda_cor = cor_hex_segura(
            request.form.get(
                "logo_borda_cor", "#D9D9D9"
            ),
            "#D9D9D9"
        )

        # ====================================================
        # PALETA E CORES PERSONALIZADAS
        # ====================================================

        paleta = request.form.get(
            "paleta", ""
        ).strip()

        if paleta in tema.PALETAS:
            entrada_cores = tema.PALETAS[paleta].copy()

        else:
            entrada_cores = request.form.to_dict()

            if not entrada_cores.get("cor_texto_suave"):
                entrada_cores["cor_texto_suave"] = (
                    request.form.get(
                        "cor_texto_secundario", ""
                    )
                )

        cores, avisos = tema.normalizar(
            entrada_cores
        )

        for aviso in avisos:
            flash(aviso, "erro")

        # ====================================================
        # FONTE DOS TÍTULOS
        # ====================================================

        fonte_h1 = request.form.get(
            "fonte_h1", "familjen"
        ).strip()

        if fonte_h1 not in banco.FONTES_H1:
            flash(
                "Selecione uma fonte válida para os títulos.",
                "erro"
            )
            return render_template(
                "admin_personalizar.html",
                config=config,
                paletas=tema.PALETAS
            )

        # ====================================================
        # TAMANHO DA IMAGEM DO BANNER
        # ====================================================

        try:
            tamanho = int(
                request.form.get(
                    "banner_tamanho", "120"
                )
            )
        except (ValueError, TypeError):
            tamanho = None

        if (
            tamanho is None
            or not (
                banco.TAMANHO_IMAGEM_MIN
                <= tamanho
                <= banco.TAMANHO_IMAGEM_MAX
            )
        ):
            flash(
                "O tamanho da imagem deve ficar entre "
                f"{banco.TAMANHO_IMAGEM_MIN} e "
                f"{banco.TAMANHO_IMAGEM_MAX} px.",
                "erro"
            )
            return render_template(
                "admin_personalizar.html",
                config=config,
                paletas=tema.PALETAS
            )

        # ====================================================
        # CONFIGURAÇÕES QUE SERÃO SALVAS
        # ====================================================

        novos = {

            "nome_loja": nome_loja,

            "mostrar_nome": (
                "1"
                if request.form.get("mostrar_nome")
                else "0"
            ),

            "logo_proporcao": proporcao,

            # Novas configurações do logo
            "logo_formato": logo_formato,
            "logo_layout": logo_layout,
            "logo_tamanho": logo_tamanho,
            "logo_borda": logo_borda,
            "logo_borda_cor": logo_borda_cor,
            "logo_borda_espessura": logo_borda_espessura,
            "logo_ajuste": logo_ajuste,

            "banner_tamanho": tamanho,

            "banner_titulo": request.form.get(
                "banner_titulo", ""
            ).strip(),

            "banner_texto": request.form.get(
                "banner_texto", ""
            ).strip(),

            "fonte_h1": fonte_h1,
        }

        # ====================================================
        # SALVAR AS CORES
        # ====================================================

        for chave in tema.CHAVES_COR:
            novos[chave] = cores[chave]

        # ====================================================
        # COMPATIBILIDADE COM CONFIGURAÇÕES ANTIGAS
        # ====================================================

        novos["cor_texto_secundario"] = (
            cores["cor_texto_suave"]
        )

        novos["cor_fundo_secundario"] = cor_hex_segura(
            request.form.get(
                "cor_fundo_secundario",
                config.get(
                    "cor_fundo_secundario",
                    banco.CONFIG_PADRAO.get(
                        "cor_fundo_secundario",
                        "#F5F5F5"
                    )
                )
            ),
            banco.CONFIG_PADRAO.get(
                "cor_fundo_secundario",
                "#F5F5F5"
            )
        )

        # ====================================================
        # PROCESSAR LOGO E BANNER
        # ====================================================

        imagens_antigas = []

        for campo, campo_remover in (
            ("logo", "remover_logo"),
            ("banner_imagem", "remover_banner"),
        ):

            imagem_atual = config.get(
                campo, ""
            ) or ""

            try:
                nova_imagem = salvar_imagem(
                    request.files.get(campo)
                )

            except ValueError as erro:
                flash(str(erro), "erro")
                return render_template(
                    "admin_personalizar.html",
                    config=config,
                    paletas=tema.PALETAS
                )

            if nova_imagem:

                novos[campo] = nova_imagem

                if imagem_atual:
                    imagens_antigas.append(
                        imagem_atual
                    )

            elif request.form.get(campo_remover):

                novos[campo] = ""

                if imagem_atual:
                    imagens_antigas.append(
                        imagem_atual
                    )

            else:
                novos[campo] = imagem_atual

        # ====================================================
        # SALVAR NO BANCO DE DADOS
        # ====================================================

        try:
            banco.salvar_config(novos)

        except Exception:

            app.logger.exception(
                "Erro ao salvar a personalização da loja."
            )

            for campo in (
                "logo",
                "banner_imagem"
            ):

                imagem = novos.get(
                    campo, ""
                )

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
                config=config,
                paletas=tema.PALETAS
            )

        # ====================================================
        # REMOVER IMAGENS ANTIGAS
        # ====================================================

        for imagem_antiga in imagens_antigas:
            remover_imagem(imagem_antiga)

        # ====================================================
        # SUCESSO
        # ====================================================

        flash(
            "Aparência da loja atualizada com sucesso!",
            "success"
        )

        return redirect(
            url_for("admin_personalizar")
        )

    # ========================================================
    # CARREGAR PÁGINA
    # ========================================================

    return render_template(
        "admin_personalizar.html",
        config=config,
        paletas=tema.PALETAS
    )


def cor_hex_segura(valor, padrao):
    valor = str(valor or "").strip()

    if (
        len(valor) == 7
        and valor.startswith("#")
        and all(c in "0123456789abcdefABCDEF" for c in valor[1:])
    ):
        return valor

    return padrao



@app.route("/loja-tema.css")
def loja_tema_css():

    config = banco.obter_config()

    cores, avisos = tema.normalizar(config)

    css = tema.gerar_css(cores)

    resposta = Response(
        css,
        mimetype="text/css"
    )

    resposta.headers["Cache-Control"] = "no-cache"

    return resposta


# =========================================================
# LOGIN DO CLIENTE
# =========================================================

@app.route("/admin/frete", methods=["GET", "POST"])
@exigir_administrador
def admin_frete():
    config = banco.obter_config()
    faixas_atuais = calculo_frete.ler_faixas(config.get("frete_faixas"))

    def mostrar(faixas=None, **extra):
        return render_template(
            "admin_frete.html",
            config={**config, **extra},
            faixas=faixas if faixas is not None else faixas_atuais,
        )

    if request.method == "POST":
        def numero(texto):
            try:
                valor = float(str(texto).strip().replace(",", "."))
            except (TypeError, ValueError):
                return None
            return valor if math.isfinite(valor) and valor >= 0 else None

        frete_padrao = numero(request.form.get("frete_fixo"))
        cep_origem = somente_digitos(request.form.get("frete_endereco_origem"))

        faixas = []
        for de, ate, valor in zip(
            request.form.getlist("faixa_de"),
            request.form.getlist("faixa_ate"),
            request.form.getlist("faixa_valor"),
        ):
            if not (de.strip() or ate.strip() or valor.strip()):
                continue                      # linha vazia
            de_n, ate_n, valor_n = numero(de), numero(ate), numero(valor)
            if None in (de_n, ate_n, valor_n) or de_n >= ate_n:
                flash("Confira as faixas: use números, e o km inicial "
                      "deve ser menor que o km final.", "erro")
                return mostrar(faixas, frete_fixo=request.form.get("frete_fixo", ""),
                               frete_endereco_origem=cep_origem)
            faixas.append({"de": de_n, "ate": ate_n, "valor": round(valor_n, 2)})

        faixas.sort(key=lambda f: f["de"])
        for anterior, atual in zip(faixas, faixas[1:]):
            if atual["de"] < anterior["ate"]:
                flash("As faixas de distância não podem se sobrepor.", "erro")
                return mostrar(faixas, frete_fixo=request.form.get("frete_fixo", ""),
                               frete_endereco_origem=cep_origem)

        if frete_padrao is None:
            flash("Digite um valor de frete padrão válido.", "erro")
            return mostrar(faixas, frete_endereco_origem=cep_origem)

        if len(faixas) > 20:
            flash("Use no máximo 20 faixas.", "erro")
            return mostrar(faixas, frete_fixo=f"{frete_padrao:.2f}",
                           frete_endereco_origem=cep_origem)

        novos = {
            "frete_fixo": f"{frete_padrao:.2f}",
            "frete_endereco_origem": cep_origem,
            "frete_faixas": json.dumps(faixas),
        }

        if faixas:
            if len(cep_origem) != 8:
                flash("Informe o CEP da loja (8 números) para calcular "
                      "o frete por distância.", "erro")
                return mostrar(faixas, frete_fixo=f"{frete_padrao:.2f}",
                               frete_endereco_origem=cep_origem)

            coord = calculo_frete.coordenadas_do_cep(cep_origem)
            if coord is None:
                flash("Não consegui localizar o CEP da loja agora. "
                      "Confira o CEP ou tente de novo em instantes.", "erro")
                return mostrar(faixas, frete_fixo=f"{frete_padrao:.2f}",
                               frete_endereco_origem=cep_origem)

            novos["frete_origem_lat"] = f"{coord[0]:.6f}"
            novos["frete_origem_lon"] = f"{coord[1]:.6f}"

        try:
            banco.salvar_config(novos)
        except ValueError as erro:
            flash(str(erro), "erro")
            return mostrar(faixas)

        flash("Frete atualizado com sucesso!", "success")
        return redirect(url_for("admin_frete"))

    return mostrar()


@app.route("/cliente/login", methods=["GET", "POST"])
@limiter.limit("5 per minute", methods=["POST"])
def login_cliente():
    if administrador_logado():
        return redirect(url_for("admin_produtos"))

    if cliente_logado():
        return redirect(url_for("index"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        senha = request.form.get("senha", "")

        if not email or not senha:
            flash("Informe seu e-mail e sua senha.", "erro")
            return render_template("login_cliente.html")

        try:
            # Se o e-mail e a senha forem de um administrador,
            # entra direto no painel. Clientes seguem o fluxo normal.
            administrador = banco.buscar_administrador_por_email(email)

            if (
                administrador is not None
                and check_password_hash(administrador["senha_hash"], senha)
            ):
                renovar_sessao()
                session["admin_id"] = administrador["id_admin"]
                session["admin_nome"] = administrador["nome"]
                session.permanent = True

                flash("Login administrativo realizado com sucesso!", "success")
                return redirect(url_for("admin_produtos"))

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
            renovar_sessao()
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
@csrf.exempt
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


@app.route("/admin/pix", methods=["GET", "POST"])
@exigir_administrador
def admin_pix():
    config = banco.obter_config()

    if request.method == "POST":
        provedor = request.form.get("pix_provedor", "estatico")
        tipo = request.form.get("pix_tipo_chave", "auto")
        chave = request.form.get("pix_chave", "").strip()
        nome = request.form.get("pix_nome", "").strip()
        cidade = request.form.get("pix_cidade", "").strip()
        mp_token = request.form.get("pix_mp_token", "").strip()
        asaas_key = request.form.get("pix_asaas_key", "").strip()
        asaas_sandbox = "1" if request.form.get("pix_asaas_sandbox") == "1" else "0"

        whatsapp_ativo = (
            "1" if request.form.get("pix_whatsapp_ativo") == "1" else "0"
        )
        whatsapp = somente_digitos(request.form.get("pix_whatsapp", ""))

        # Segredos em branco = manter o que já está salvo.
        mp_token = mp_token or config.get("pix_mp_token", "")
        asaas_key = asaas_key or config.get("pix_asaas_key", "")

        erro = None
        chave_final = chave

        if provedor not in pagamentos.PROVEDORES:
            erro = "Escolha uma forma de pagamento válida."
        elif tipo not in pagamentos.TIPOS_CHAVE:
            erro = "Tipo de chave inválido."
        elif provedor == "mercadopago" and not mp_token:
            erro = "Informe o Access Token do Mercado Pago."
        elif provedor == "asaas" and not asaas_key:
            erro = "Informe a chave de API do Asaas."
        elif whatsapp_ativo == "1" and not 10 <= len(whatsapp) <= 13:
            erro = "Informe um WhatsApp válido com DDD."
        elif provedor in ("estatico", "mercadopago", "asaas") and (
            chave or provedor == "estatico"
        ):
            # Chave Pix: obrigatória no estático, opcional (reserva) nos demais.
            try:
                chave_final, _ = pagamentos.validar_chave(chave, tipo)
                if len(nome) < 2 or len(cidade) < 2:
                    raise ValueError(
                        "Informe o nome e a cidade do recebedor."
                    )
            except ValueError as e:
                erro = str(e)

        if erro:
            flash(erro, "erro")
        else:
            if whatsapp and not whatsapp.startswith("55"):
                whatsapp = "55" + whatsapp

            token = config.get("pix_webhook_token") or pagamentos.novo_token_webhook()

            banco.salvar_config({
                "pix_provedor": provedor,
                "pix_tipo_chave": tipo,
                "pix_chave": chave_final,
                "pix_nome": nome,
                "pix_cidade": cidade,
                "pix_mp_token": mp_token,
                "pix_asaas_key": asaas_key,
                "pix_asaas_sandbox": asaas_sandbox,
                "pix_webhook_token": token,
                "pix_whatsapp": whatsapp,
                "pix_whatsapp_ativo": whatsapp_ativo,
            })

            flash("Configuração de pagamento salva!", "success")
            return redirect(url_for("admin_pix"))

        config = {
            **config,
            "pix_provedor": provedor,
            "pix_tipo_chave": tipo,
            "pix_chave": chave,
            "pix_nome": nome,
            "pix_cidade": cidade,
            "pix_asaas_sandbox": asaas_sandbox,
            "pix_whatsapp": whatsapp,
            "pix_whatsapp_ativo": whatsapp_ativo,
        }

    url_webhook = None
    if config.get("pix_webhook_token") and config.get("pix_provedor") in ("mercadopago", "asaas"):
        url_webhook = url_for(
            "webhook_pagamento",
            provedor=config["pix_provedor"],
            token=config["pix_webhook_token"],
            _external=True,
        )

    return render_template(
        "admin_pix.html",
        config=config,
        provedores=pagamentos.PROVEDORES,
        tipos_chave=pagamentos.TIPOS_CHAVE,
        url_webhook=url_webhook,
        tem_mp=bool(config.get("pix_mp_token")),
        tem_asaas=bool(config.get("pix_asaas_key")),
    )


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
            renovar_sessao()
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

@app.route("/admin/categorias", methods=["GET", "POST"])
@exigir_administrador
def admin_categorias():

    if request.method == "POST":
        nome_categoria = request.form.get(
            "nome_categoria", ""
        ).strip()

        try:
            banco.adicionar_categoria(nome_categoria)

            flash(
                "Categoria cadastrada com sucesso!",
                "success"
            )

            return redirect(
                url_for("admin_categorias")
            )

        except ValueError as erro:
            flash(str(erro), "erro")

        except sqlite3.IntegrityError:
            flash(
                "Essa categoria já está cadastrada.",
                "erro"
            )

    # ========================================================
    # PAGINAÇÃO
    # ========================================================

    por_pagina = 10

    try:
        pagina = int(request.args.get("pagina", 1))
    except (TypeError, ValueError):
        pagina = 1

    pagina = max(1, pagina)

    todas_categorias = banco.listar_categorias() or []

    total_categorias = len(todas_categorias)

    paginas = max(
        1,
        (total_categorias + por_pagina - 1) // por_pagina
    )

    pagina = min(pagina, paginas)

    inicio = (pagina - 1) * por_pagina

    categorias = todas_categorias[
        inicio:inicio + por_pagina
    ]

    faixa_paginas = range(
        max(1, pagina - 2),
        min(paginas, pagina + 2) + 1
    )

    return render_template(
        "categorias.html",
        categorias=categorias,
        pagina=pagina,
        paginas=paginas,
        faixa_paginas=faixa_paginas,
        total_categorias=total_categorias
    )

@app.route(
    "/admin/categorias/excluir/<int:id_categoria>",
    methods=["POST"]
)
@exigir_administrador
def excluir_categoria_admin(id_categoria):
    try:
        banco.excluir_categoria(id_categoria)

        flash(
            "Categoria excluída com sucesso. "
            "Os produtos associados agora estão sem categoria.",
            "success"
        )

    except ValueError as erro:
        flash(str(erro), "erro")

    except sqlite3.Error:
        app.logger.exception("Erro ao excluir categoria.")
        flash("Não foi possível excluir esta categoria.", "erro")

    return redirect(url_for("admin_categorias"))

@app.route("/admin/conta", methods=["GET", "POST"])
@exigir_administrador
@limiter.limit("10 per minute", methods=["POST"])
def admin_conta():
    id_admin = session.get("admin_id")
    administrador = banco.buscar_administrador_por_id(id_admin)

    if administrador is None:
        renovar_sessao(manter=())
        flash("Conta de administrador não encontrada.", "erro")
        return redirect(url_for("login_admin"))

    if request.method == "POST":
        acao = request.form.get("acao")
        senha_atual = request.form.get("senha_atual", "")

        # As duas alterações exigem a senha atual.
        if not check_password_hash(administrador["senha_hash"], senha_atual):
            flash("A senha atual está incorreta.", "erro")
            return render_template("admin_conta.html", admin=administrador)

        if acao == "email":
            novo_email = request.form.get("novo_email", "").strip().lower()
            valido, mensagem = validar_email(novo_email)

            if not valido:
                flash(mensagem, "erro")
                return render_template("admin_conta.html", admin=administrador)

            # Evita o mesmo e-mail numa conta de cliente (o login confere
            # primeiro se é administrador).
            if banco_loja.buscar_cliente_por_email(novo_email):
                flash("Este e-mail já está em uso.", "erro")
                return render_template("admin_conta.html", admin=administrador)

            try:
                banco.atualizar_email_administrador(id_admin, novo_email)
            except ValueError as erro:
                flash(str(erro), "erro")
                return render_template("admin_conta.html", admin=administrador)

            flash("E-mail alterado! Use o novo e-mail para entrar.", "success")
            return redirect(url_for("admin_conta"))

        if acao == "senha":
            nova_senha = request.form.get("nova_senha", "")
            confirmar = request.form.get("confirmar_senha", "")
            valido, mensagem = validar_senha(nova_senha)

            if not valido:
                flash(mensagem, "erro")
                return render_template("admin_conta.html", admin=administrador)

            if nova_senha != confirmar:
                flash("As senhas não coincidem.", "erro")
                return render_template("admin_conta.html", admin=administrador)

            banco.atualizar_senha_administrador(
                id_admin, generate_password_hash(nova_senha)
            )

            # Renova a sessão (segurança) e mantém o admin logado.
            renovar_sessao()
            session["admin_id"] = administrador["id_admin"]
            session["admin_nome"] = administrador["nome"]
            session.permanent = True

            flash("Senha alterada com sucesso!", "success")
            return redirect(url_for("admin_conta"))

        flash("Ação inválida.", "erro")

    return render_template("admin_conta.html", admin=administrador)

@app.route("/admin/logout", methods=["POST"])
@csrf.exempt
def logout_admin():
    # Sair nunca deve falhar por token desatualizado.
    if not administrador_logado():
        return redirect(url_for("login_admin"))

    renovar_sessao(manter=())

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

#-------ESQUECER SENHA-------#
def enviar_email_recuperacao(destinatario, link):
    host = os.environ.get("SMTP_HOST")
    porta = int(os.environ.get("SMTP_PORT", "587"))
    usuario = os.environ.get("SMTP_USER")
    # Senhas de app do Gmail aparecem com espaços (xxxx xxxx xxxx xxxx).
    senha_smtp = (os.environ.get("SMTP_PASSWORD") or "").replace(" ", "")
    remetente = os.environ.get("SMTP_FROM", usuario)

    if not all([host, usuario, senha_smtp, remetente]):
        raise RuntimeError(
            "Configure SMTP_HOST, SMTP_USER, SMTP_PASSWORD e SMTP_FROM."
        )

    mensagem = EmailMessage()
    mensagem["Subject"] = "Redefinição de senha"
    mensagem["From"] = remetente
    mensagem["To"] = destinatario
    mensagem.set_content(
        "Recebemos uma solicitação para redefinir a senha da sua conta.\n\n"
        f"Acesse este link para criar uma nova senha:\n{link}\n\n"
        "O link expira em 30 minutos e só pode ser usado uma vez.\n"
        "Se não foi você, ignore este e-mail."
    )

    contexto = ssl.create_default_context()

    if porta == 465:
        with smtplib.SMTP_SSL(host, porta, timeout=20, context=contexto) as servidor:
            servidor.login(usuario, senha_smtp)
            servidor.send_message(mensagem)
        return

    with smtplib.SMTP(host, porta, timeout=20) as servidor:
        servidor.ehlo()
        servidor.starttls(context=contexto)
        servidor.ehlo()
        servidor.login(usuario, senha_smtp)
        servidor.send_message(mensagem)


def explicar_erro_email(erro):
    """Traduz o erro do envio de e-mail para uma dica clara no terminal."""
    if isinstance(erro, smtplib.SMTPAuthenticationError):
        return ("O servidor recusou o login. No Gmail é preciso ativar a "
                "verificação em duas etapas e criar uma 'Senha de app' "
                "(16 letras) para colocar em SMTP_PASSWORD no .env.")
    if isinstance(erro, RuntimeError):
        return str(erro)
    if isinstance(erro, (TimeoutError, OSError)):
        return ("Não foi possível conectar ao servidor de e-mail. "
                "Confira a internet, SMTP_HOST e SMTP_PORT.")
    return f"{type(erro).__name__}: {erro}"


@app.route(
    "/cliente/esqueci-senha",
    methods=["GET", "POST"]
)
@limiter.limit("5 per hour", methods=["POST"])
def esqueci_senha_cliente():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()

        try:
            # Procura primeiro uma conta de cliente; se não houver,
            # procura um administrador com esse e-mail.
            tipo = None
            id_conta = None

            conta = banco_loja.buscar_cliente_por_email(email)

            if conta:
                tipo, id_conta = "cliente", conta["id_conta"]
            else:
                administrador = banco.buscar_administrador_por_email(email)
                if administrador:
                    tipo, id_conta = "admin", administrador["id_admin"]

            # A resposta é igual exista ou não uma conta,
            # para não revelar quais e-mails estão cadastrados.
            if tipo:
                token = secrets.token_urlsafe(32)
                token_hash = hashlib.sha256(
                    token.encode("utf-8")
                ).hexdigest()

                banco.registrar_token_redefinicao(
                    tipo,
                    id_conta,
                    token_hash,
                    validade_minutos=30
                )

                link = url_for(
                    "redefinir_senha_cliente",
                    token=token,
                    _external=True
                )

                try:
                    enviar_email_recuperacao(email, link)

                except Exception as erro_email:
                    app.logger.error(
                        "Falha ao enviar e-mail de recuperação: %s",
                        explicar_erro_email(erro_email)
                    )

                    if os.environ.get("FLASK_ENVIRONMENT") == "production":
                        raise

                    # Só em desenvolvimento: mostra o link no terminal
                    # para você poder testar sem e-mail configurado.
                    print(
                        "\n=== LINK DE REDEFINIÇÃO (somente desenvolvimento) ===\n"
                        f"{link}\n"
                        "======================================================\n"
                    )

            flash(
                "Se esse e-mail estiver cadastrado, "
                "você receberá um link para redefinir a senha.",
                "success"
            )
            return redirect(url_for("login_cliente"))

        except Exception:
            app.logger.exception(
                "Erro ao solicitar redefinição de senha."
            )
            flash(
                "Não foi possível enviar o e-mail agora. "
                "Confira a configuração de e-mail e tente novamente.",
                "erro"
            )

    return render_template("esqueci_senha_cliente.html")


@app.route(
    "/cliente/redefinir-senha/<token>",
    methods=["GET", "POST"]
)
@limiter.limit("5 per minute", methods=["POST"])
def redefinir_senha_cliente(token):
    if request.method == "POST":
        nova_senha = request.form.get("nova_senha", "")
        confirmar_senha = request.form.get("confirmar_senha", "")

        valido, mensagem = validar_senha(nova_senha)

        if not valido:
            flash(mensagem, "erro")
            return render_template(
                "redefinir_senha_cliente.html",
                token=token
            )

        if nova_senha != confirmar_senha:
            flash("As senhas não coincidem.", "erro")
            return render_template(
                "redefinir_senha_cliente.html",
                token=token
            )

        token_hash = hashlib.sha256(
            token.encode("utf-8")
        ).hexdigest()

        atualizado = banco.redefinir_senha_com_token(
            token_hash,
            generate_password_hash(nova_senha)
        )

        if not atualizado:
            flash(
                "Este link é inválido, expirou ou já foi usado. "
                "Solicite outro link.",
                "erro"
            )
            return redirect(url_for("esqueci_senha_cliente"))

        flash("Sua senha foi redefinida. Entre com a nova senha.", "success")
        return redirect(url_for("login_cliente"))

    return render_template(
        "redefinir_senha_cliente.html",
        token=token
    )

@app.route(
    "/cliente/alterar-senha",
    methods=["GET", "POST"]
)
@exigir_cliente
@limiter.limit("5 per minute", methods=["POST"])
def alterar_senha_cliente():
    if request.method == "GET":
        return render_template("alterar_senha_cliente.html")

    cliente_id = session.get("cliente_id")
    senha_atual = request.form.get("senha_atual", "")
    nova_senha = request.form.get("nova_senha", "")
    confirmar_senha = request.form.get("confirmar_senha", "")

    conta = banco_loja.buscar_conta_cliente_por_id(cliente_id)

    if conta is None:
        flash("Conta não encontrada.", "erro")
        return redirect(url_for("login_cliente"))

    if not check_password_hash(conta["senha_hash"], senha_atual):
        flash("A senha atual está incorreta.", "erro")
        return render_template("alterar_senha_cliente.html")

    valido, mensagem = validar_senha(nova_senha)
    if not valido:
        flash(mensagem, "erro")
        return render_template("alterar_senha_cliente.html")

    if nova_senha != confirmar_senha:
        flash("As novas senhas não coincidem.", "erro")
        return render_template("alterar_senha_cliente.html")

    try:
        atualizado = banco_loja.atualizar_senha_cliente(
            cliente_id,
            generate_password_hash(nova_senha)
        )

        if not atualizado:
            flash("Não foi possível atualizar a senha.", "erro")
            return render_template("alterar_senha_cliente.html")

        flash("Senha alterada com sucesso.", "success")
        return redirect(url_for("index"))

    except Exception:
        app.logger.exception("Erro ao alterar a senha do cliente.")
        flash("Não foi possível alterar a senha agora.", "erro")
        return render_template("alterar_senha_cliente.html")

@app.route("/admin/produtos")
@exigir_administrador
def admin_produtos():
    q = request.args.get("q", "").strip()
    filtro = request.args.get("filtro", "todos")
    categoria_id = request.args.get("categoria_id", type=int)

    pagina = max(
        1,
        request.args.get("pagina", 1, type=int)
    )

    por_pagina = 12

    produtos, total = banco.listar_produtos_paginado(
        q=q,
        filtro=filtro,
        categoria_id=categoria_id,
        limite=por_pagina,
        offset=(pagina - 1) * por_pagina
    )

    paginas = max(1, math.ceil(total / por_pagina))
    pagina = min(pagina, paginas)

    if total and request.args.get("pagina", 1, type=int) != pagina:
        produtos, total = banco.listar_produtos_paginado(
            q=q,
            filtro=filtro,
            categoria_id=categoria_id,
            limite=por_pagina,
            offset=(pagina - 1) * por_pagina
        )

    faixa_paginas = range(
        max(1, pagina - 2),
        min(paginas, pagina + 2) + 1
    )

    con = conectar_banco()

    try:
        destaques_ids = {
            r["produto_id"]
            for r in con.execute(
                "SELECT produto_id FROM produtos_destaque"
            ).fetchall()
        }

    except sqlite3.OperationalError:
        destaques_ids = set()

    finally:
        con.close()

    return render_template(
        "produtos.html",
        produto=produtos,
        pagina=pagina,
        paginas=paginas,
        total=total,
        q=q,
        filtro=filtro,
        categoria_id=categoria_id,
        categorias=banco.listar_categorias(),
        destaques_ids=destaques_ids,
        faixa_paginas=faixa_paginas
    )

@app.route("/admin/produtos/acao-em-massa", methods=["POST"])
@exigir_administrador
def produtos_acao_massa():
    ids = [int(x) for x in request.form.getlist("produto_ids") if x.isdigit()]
    acao = request.form.get("acao")
    con = conectar_banco()
    try:
        if acao in ("ativar_todos", "desativar_todos"):
            con.execute("UPDATE produtos SET ativo=? WHERE COALESCE(arquivado, 0)=0", (1 if acao == "ativar_todos" else 0,))
            con.commit()
            flash("Status atualizado para todos os produtos.", "success")
        elif ids and acao in ("ativar", "desativar"):
            con.executemany("UPDATE produtos SET ativo=? WHERE id_produto=? AND COALESCE(arquivado, 0)=0", [(1 if acao == "ativar" else 0, i) for i in ids])
            con.commit()
            flash("Ação aplicada aos produtos selecionados.", "success")
        else:
            flash("Selecione produtos e uma ação válida.", "erro")
    finally:
        con.close()
    return redirect(url_for("admin_produtos"))


# Recursos adicionais integrados ao projeto original
import melhorias
app.register_blueprint(melhorias.bp)

# =========================================================
# INICIALIZAÇÃO
# =========================================================
if __name__ == "__main__":
    banco.criar_banco()
    banco_loja.criar_banco()
    with app.app_context():
        melhorias.init_db()
    banco_loja.garantir_colunas_pagamento()
    banco_loja.garantir_colunas_item_combo()
    garantir_colunas_promocoes()
    inicializar_administrador()

    app.run(debug=False)