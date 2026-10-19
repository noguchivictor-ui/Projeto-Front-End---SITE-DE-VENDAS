
from flask import Flask, render_template, request, redirect, url_for, flash, session
import banco
import banco_loja
import os
import uuid
from werkzeug.utils import secure_filename
from validacoes import (
    validar_nomeCliente,
    validar_nomeProduto,
    validar_telefone,
    validar_cep,
    validar_endereco,
    validar_preco,
    validar_estoque,
    validar_cpf
)

app = Flask(__name__)

PASTA_IMAGENS = os.path.join(app.static_folder, "imagens")
os.makedirs(PASTA_IMAGENS, exist_ok=True)

EXTENSOES_PERMITIDAS = {".jpg", ".jpeg", ".png", ".webp"}

app.secret_key = "vmy.232224"


# ==========================================
# FUNÇÕES AUXILIARES
# ==========================================

def somente_digitos(texto):
    return "".join(c for c in (texto or "") if c.isdigit())


def ler_quantidade(padrao=1):
    try:
        return int(request.form.get("quantidade", padrao))
    except (TypeError, ValueError):
        return 0


def montar_carrinho():
    """Devolve os produtos do carrinho e o valor total."""
    produtos_carrinho = []
    valor_total = 0

    for item in session.get("carrinho", []):
        produto = banco.buscar_produto(item["id_produto"])

        if produto is not None:
            subtotal = produto["preco"] * item["quantidade"]

            produtos_carrinho.append({
                "produto": produto,
                "quantidade": item["quantidade"],
                "subtotal": subtotal
            })

            valor_total += subtotal

    return produtos_carrinho, valor_total


@app.context_processor
def injetar_carrinho():
    """Disponibiliza a quantidade de itens em todos os templates."""
    return {
        "qtd_carrinho": sum(
            item["quantidade"]
            for item in session.get("carrinho", [])
        )
    }


# ==========================================
# LOJA - VISÃO DO CLIENTE
# ==========================================

@app.route("/")
def index():
    produtos = banco.listar_produtos()
    return render_template("loja_home.html", produto=produtos)


@app.route("/produtos")
def produtos():
    produtos = banco.listar_produtos()

    busca = request.args.get("q", "").strip().lower()

    if busca:
        produtos = [
            p for p in produtos
            if busca in p["nome_produto"].lower()
        ]

    return render_template("loja_produtos.html", produto=produtos)


# ==========================================
# ADMINISTRAÇÃO - PRODUTOS
# ==========================================

@app.route("/admin/produtos")
def admin_produtos():
    produtos = banco.listar_produtos()
    return render_template("produtos.html", produto=produtos)


@app.route("/produtos/cadastrar", methods=["GET", "POST"])
def cadastrar_produtos():

        if request.method == "POST":
            nome_produto = request.form.get("nome_produto")
            descricao = request.form.get("descricao")
            preco = request.form.get("preco")
            estoque = request.form.get("estoque")

            valido, mensagem = validar_nomeProduto(nome_produto)

            if not valido:
                flash(mensagem, "erro")
                return render_template("cadastrar_produtos.html")

            valido, mensagem = validar_preco(preco)

            if not valido:
                flash(mensagem, "erro")
                return render_template("cadastrar_produtos.html")

            valido, mensagem = validar_estoque(estoque)

            if not valido:
                flash(mensagem, "erro")
                return render_template("cadastrar_produtos.html")

            preco = float(preco)
            estoque = int(estoque)

            arquivo = request.files.get("imagem")

            try:
                nome_imagem = salvar_imagem(arquivo)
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

            flash("Produto cadastrado com sucesso!", "success")
            return redirect(url_for("admin_produtos"))

        return render_template("cadastrar_produtos.html")


@app.route("/produtos/editar/<int:id_produtos>", methods=["GET", "POST"])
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

                valido, mensagem = validar_nomeProduto(nome_produto)

                if not valido:
                        flash(mensagem, "erro")
                        return render_template("editar_produto.html", produto=produto)

                valido, mensagem = validar_preco(preco)

                if not valido:
                        flash(mensagem, "erro")
                        return render_template("editar_produto.html", produto=produto)

                valido, mensagem = validar_estoque(estoque)

                if not valido:
                        flash(mensagem, "erro")
                        return render_template("editar_produto.html", produto=produto)

                preco = float(preco)
                estoque = int(estoque)

                nome_imagem = produto["imagem"]
                arquivo = request.files.get("imagem")

                if arquivo and arquivo.filename:
                    try:
                        nova_imagem = salvar_imagem(arquivo)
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

                flash("Produto atualizado com sucesso!", "success")
                return redirect(url_for("admin_produtos")) 
        return render_template("editar_produto.html", produto=produto)


# ATIVAR / INATIVAR PRODUTOS
@app.route(
    "/produtos/alterar-status/<int:id_produto>",
    methods=["POST"]
)
def alterar_status_produto(id_produto):

    produto = banco.buscar_produto(id_produto)

    if produto is None:
        flash("Produto não encontrado!", "erro")
        return redirect(url_for("admin_produtos"))

    status_atual = produto["ativo"]
    novo_status = 0 if status_atual else 1

    banco.atualizar_status_produto(id_produto, novo_status)

    if novo_status:
        flash("Produto ativado com sucesso!", "success")
    else:
        flash("Produto inativado com sucesso!", "success")

    return redirect(url_for("admin_produtos"))


@app.route("/produtos/excluir/<int:id_produto>", methods=["POST"])
def excluir_produto(id_produto):

    produto = banco.buscar_produto(id_produto)

    if produto is None:
        flash("Produto não encontrado!", "erro")
        return redirect(url_for("admin_produtos"))

    banco.excluir_produto(id_produto)

    flash("Produto excluído com sucesso!", "success")
    return redirect(url_for("admin_produtos"))


# ==========================================
# ADMINISTRAÇÃO - CLIENTES
# ==========================================

@app.route("/clientes")
def clientes():
    clientes = banco.listar_clientes()
    return render_template("clientes.html", clientes=clientes)


@app.route("/clientes/cadastrar", methods=["GET", "POST"])
def cadastrar_clientes():

    if request.method == "POST":
        nome_cliente = request.form.get("nome_cliente")
        telefone = request.form.get("telefone")
        cpf = request.form.get("cpf")
        cep = request.form.get("cep")
        endereco = request.form.get("endereco")

        valido, mensagem = validar_nomeCliente(nome_cliente)

        if not valido:
            flash(mensagem, "erro")
            return render_template("cadastrar_clientes.html")

        valido, mensagem = validar_telefone(telefone)

        if not valido:
            flash(mensagem, "erro")
            return render_template("cadastrar_clientes.html")

        valido, mensagem = validar_cpf(cpf)

        if not valido:
            flash(mensagem, "erro")
            return render_template("cadastrar_clientes.html")

        valido, mensagem = validar_cep(cep)

        if not valido:
            flash(mensagem, "erro")
            return render_template("cadastrar_clientes.html")

        valido, mensagem = validar_endereco(endereco)

        if not valido:
            flash(mensagem, "erro")
            return render_template("cadastrar_clientes.html")

        banco.adicionar_cliente(
            nome_cliente,
            telefone,
            cpf,
            cep,
            endereco
        )

        flash("Cliente cadastrado com sucesso!", "success")
        return redirect(url_for("clientes"))

    return render_template("cadastrar_clientes.html")


@app.route("/clientes/editar/<int:id_cliente>", methods=["GET", "POST"])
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

        valido, mensagem = validar_nomeCliente(nome_cliente)

        if not valido:
            flash(mensagem, "erro")
            return render_template("editar_cliente.html", cliente=cliente)

        valido, mensagem = validar_telefone(telefone)

        if not valido:
            flash(mensagem, "erro")
            return render_template("editar_cliente.html", cliente=cliente)

        valido, mensagem = validar_cpf(cpf)

        if not valido:
            flash(mensagem, "erro")
            return render_template("editar_cliente.html", cliente=cliente)

        valido, mensagem = validar_cep(cep)

        if not valido:
            flash(mensagem, "erro")
            return render_template("editar_cliente.html", cliente=cliente)

        valido, mensagem = validar_endereco(endereco)

        if not valido:
            flash(mensagem, "erro")
            return render_template("editar_cliente.html", cliente=cliente)

        banco.atualizar_cliente(
            id_cliente,
            nome_cliente,
            telefone,
            cpf,
            cep,
            endereco
        )

        flash("Cliente atualizado com sucesso!", "success")
        return redirect(url_for("clientes"))

    return render_template("editar_cliente.html", cliente=cliente)


@app.route("/clientes/excluir/<int:id_cliente>", methods=["POST"])
def excluir_cliente(id_cliente):

    cliente = banco.buscar_cliente(id_cliente)

    if cliente is None:
        flash("Cliente não encontrado!", "erro")
        return redirect(url_for("clientes"))

    banco.excluir_cliente(id_cliente)

    flash("Cliente excluído com sucesso!", "success")
    return redirect(url_for("clientes"))


# ==========================================
# ADMINISTRAÇÃO - PEDIDOS
# ==========================================

@app.route("/pedido")
def pedido():
    pedido = banco.listar_pedido()
    return render_template("pedido.html", pedido=pedido)


@app.route("/pedido/<int:id_pedido>")
def visualizar_pedido(id_pedido):

    pedido = banco.buscar_pedido(id_pedido)

    if pedido is None:
        flash("Pedido não encontrado!", "erro")
        return redirect(url_for("pedido"))

    itens_pedido = banco.listar_itens_pedidos(id_pedido)

    return render_template(
        "visualizar_pedido.html",
        pedido=pedido,
        itens_pedido=itens_pedido
    )


@app.route("/pedido/<int:id_pedido>/status", methods=["POST"])
def atualizar_status_pedido(id_pedido):

    pedido = banco.buscar_pedido(id_pedido)

    if pedido is None:
        flash("Pedido não encontrado!", "erro")
        return redirect(url_for("pedido"))

    status = request.form.get("status")
    banco.atualizar_pedido_status(id_pedido, status)

    flash("Status do pedido atualizado com sucesso!", "success")

    return redirect(
        url_for("visualizar_pedido", id_pedido=id_pedido)
    )


@app.route("/pedido/item/<int:id_pedido>/excluir", methods=["POST"])
def excluir_item_pedido(id_pedido):

    banco.excluir_item_pedido(id_pedido)

    flash("Item removido do pedido com sucesso!", "success")
    return redirect(request.referrer or url_for("pedido"))


# ==========================================
# CARRINHO
# ==========================================

@app.route("/carrinho")
def carrinho():

    produtos_carrinho, valor_total = montar_carrinho()

    return render_template(
        "loja_carrinho.html",
        produtos_carrinho=produtos_carrinho,
        valor_total=valor_total
    )


@app.route("/carrinho/adicionar/<int:id_produto>", methods=["POST"])
def adicionar_carrinho(id_produto):

    produto = banco.buscar_produto(id_produto)

    if produto is None:
        flash("Produto não encontrado!", "erro")
        return redirect(url_for("produtos"))

    quantidade = ler_quantidade()

    if quantidade <= 0:
        flash("A quantidade deve ser maior que zero.", "erro")
        return redirect(url_for("produtos"))

    if quantidade > produto["estoque"]:
        flash("Quantidade maior que o estoque disponível.", "erro")
        return redirect(url_for("produtos"))

    carrinho = session.get("carrinho", [])

    for item in carrinho:
        if item["id_produto"] == id_produto:
            nova_quantidade = item["quantidade"] + quantidade

            if nova_quantidade > produto["estoque"]:
                flash(
                    "Quantidade solicitada maior que o estoque disponível.",
                    "erro"
                )
                return redirect(url_for("produtos"))

            item["quantidade"] = nova_quantidade
            break

    else:
        carrinho.append({
            "id_produto": id_produto,
            "quantidade": quantidade
        })

    session["carrinho"] = carrinho
    session.modified = True

    flash("Produto adicionado ao carrinho!", "success")
    return redirect(url_for("carrinho"))


@app.route("/carrinho/remover/<int:id_produto>", methods=["POST"])
def remover_carrinho(id_produto):

    carrinho = [
        item for item in session.get("carrinho", [])
        if item["id_produto"] != id_produto
    ]

    session["carrinho"] = carrinho

    flash("Produto removido do carrinho.", "success")
    return redirect(url_for("carrinho"))


@app.route("/carrinho/alterar/<int:id_produto>", methods=["POST"])
def alterar_quantidade_carrinho(id_produto):

    nova_quantidade = ler_quantidade()
    produto = banco.buscar_produto(id_produto)

    if produto is None:
        flash("Produto não encontrado.", "erro")
        return redirect(url_for("carrinho"))

    if nova_quantidade <= 0:
        flash(
            "A quantidade mínima é 1. Para tirar o item, use Remover.",
            "erro"
        )
        return redirect(url_for("carrinho"))

    if nova_quantidade > produto["estoque"]:
        flash("Quantidade maior que o estoque disponível.", "erro")
        return redirect(url_for("carrinho"))

    carrinho = session.get("carrinho", [])

    for item in carrinho:
        if item["id_produto"] == id_produto:
            item["quantidade"] = nova_quantidade
            break

    session["carrinho"] = carrinho
    session.modified = True

    return redirect(url_for("carrinho"))


@app.route("/carrinho/limpar", methods=["POST"])
def limpar_carrinho():

    session["carrinho"] = []

    flash("Carrinho esvaziado.", "success")
    return redirect(url_for("carrinho"))


# ==========================================
# FINALIZAÇÃO E ACOMPANHAMENTO DO PEDIDO
# ==========================================

@app.route("/checkout")
def checkout():

    produtos_carrinho, valor_total = montar_carrinho()

    if not produtos_carrinho:
        flash("Seu carrinho está vazio.", "erro")
        return redirect(url_for("carrinho"))

    return render_template(
        "loja_checkout.html",
        produtos_carrinho=produtos_carrinho,
        valor_total=valor_total,
        dados=None
    )


@app.route("/pedido/criar", methods=["POST"])
def criar_pedido():

    produtos_carrinho, valor_total = montar_carrinho()

    if not produtos_carrinho:
        flash("Seu carrinho está vazio.", "erro")
        return redirect(url_for("carrinho"))

    dados = {
        "nome_cliente": request.form.get("nome_cliente", "").strip(),
        "telefone": somente_digitos(request.form.get("telefone")),
        "cpf": somente_digitos(request.form.get("cpf")),
        "cep": somente_digitos(request.form.get("cep")),
        "endereco": request.form.get("endereco", "").strip()
    }

    def voltar_ao_checkout(mensagem):
        flash(mensagem, "erro")

        return render_template(
            "loja_checkout.html",
            produtos_carrinho=produtos_carrinho,
            valor_total=valor_total,
            dados=dados
        )

    validacoes_campos = [
        validar_nomeCliente(dados["nome_cliente"]),
        validar_telefone(dados["telefone"]),
        validar_cpf(dados["cpf"]),
        validar_cep(dados["cep"]),
        validar_endereco(dados["endereco"])
    ]

    for valido, mensagem in validacoes_campos:
        if not valido:
            return voltar_ao_checkout(mensagem)

    itens = [
        (item["produto"]["id_produto"], item["quantidade"])
        for item in produtos_carrinho
    ]

    try:
        id_pedido = banco_loja.finalizar_compra(dados, itens)

    except ValueError as erro:
        return voltar_ao_checkout(str(erro))

    except Exception:
        app.logger.exception("Erro ao criar pedido")
        return voltar_ao_checkout(
            "Não foi possível concluir o pedido. Tente novamente."
        )

    session["carrinho"] = []

    flash("Pedido realizado com sucesso!", "success")

    return redirect(
        url_for(
            "pedido_confirmado",
            id_pedido=id_pedido,
            cpf=dados["cpf"]
        )
    )


@app.route("/pedido/<int:id_pedido>/confirmado")
def pedido_confirmado(id_pedido):

    cpf = somente_digitos(request.args.get("cpf"))
    pedido = banco_loja.buscar_pedido_do_cliente(id_pedido, cpf)

    if pedido is None:
        flash(
            "Pedido não encontrado. Consulte pelo seu CPF.",
            "erro"
        )
        return redirect(url_for("meus_pedidos"))

    itens_pedido = banco_loja.listar_itens_com_nome(id_pedido)

    return render_template(
        "loja_pedido_confirmado.html",
        pedido=pedido,
        itens_pedido=itens_pedido
    )


@app.route("/meus-pedidos")
def meus_pedidos():

    cpf = somente_digitos(request.args.get("cpf"))
    pedidos = banco_loja.listar_pedidos_por_cpf(cpf) if cpf else []

    return render_template(
        "loja_meus_pedidos.html",
        pedidos=pedidos
    )


# ==========================================
# IMAGENS
# ==========================================

def salvar_imagem(arquivo):

        if not arquivo or not arquivo.filename:
            return None

        nome_seguro = secure_filename(arquivo.filename)
        extensao = os.path.splitext(nome_seguro)[1].lower()

        if extensao not in EXTENSOES_PERMITIDAS:
            raise ValueError("Escolha uma imagem JPG, PNG ou WEBP.")

        nome_imagem = uuid.uuid4().hex + extensao
        caminho = os.path.join(PASTA_IMAGENS, nome_imagem)

        arquivo.save(caminho)
        return nome_imagem


if __name__ == "__main__":
    banco.criar_banco()
    app.run(debug=True)
