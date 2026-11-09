
import io
import base64
import segno


# ============================================================
# GERAÇÃO DO QR CODE PIX EM PNG
# ============================================================

def gerar_png(texto, borda=4):

    if not texto:
        raise ValueError("Conteúdo do QR Code não informado.")

    qr = segno.make(
        str(texto),
        error="M",
        mode="byte",
        micro=False,
        boost_error=False
    )

    arquivo = io.BytesIO()

    qr.save(
        arquivo,
        kind="png",
        scale=8,
        border=borda,
        dark="#000000",
        light="#FFFFFF"
    )

    return base64.b64encode(
        arquivo.getvalue()
    ).decode("ascii")
