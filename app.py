import streamlit as st
import os
import shutil
import zipfile
import re
import time
import pandas as pd
from pypdf import PdfReader, PdfWriter
import pdf2image
import pytesseract

# --- DADOS DE CONTROLE DE VERSÃO E ATUALIZAÇÃO ---
VERSAO_SISTEMA = "v2.4"
ULTIMA_ATUALIZACAO = "11/12/2026 às 15:30"
NOVIDADES_ATUALIZACAO = [
    "📸 Reconhecimento automático de folhas com fotos/anexos após a OS.",
    "🔄 Auto-rotação inteligente: páginas na horizontal viram retrato (vertical).",
    "🛡️ Blindagem tripla anti-mesclagem de ordens diferentes.",
    "📊 Tabela de auditoria com contagem de páginas e fotos por OS."
]

# --- CONFIGURAÇÃO DA PÁGINA ---
st.set_page_config(
    page_title="Nexus OS | OCR Avançado Fogás", 
    page_icon="⚡", 
    layout="wide", 
    initial_sidebar_state="collapsed"
)

# --- ESTILIZAÇÃO E ANIMAÇÃO ---
st.markdown("""
    <style>
    @keyframes neonGlow {
        0% { text-shadow: 0 0 5px #00e676, 0 0 10px #00e676; }
        50% { text-shadow: 0 0 20px #00e676, 0 0 35px #00e676; }
        100% { text-shadow: 0 0 5px #00e676, 0 0 10px #00e676; }
    }
    @keyframes pulseDot {
        0% { transform: scale(0.95); box-shadow: 0 0 0 0 rgba(0, 230, 118, 0.7); }
        70% { transform: scale(1); box-shadow: 0 0 0 8px rgba(0, 230, 118, 0); }
        100% { transform: scale(0.95); box-shadow: 0 0 0 0 rgba(0, 230, 118, 0); }
    }
    .main-banner {
        font-size: 2.1rem;
        font-weight: 900;
        color: #00e676;
        text-transform: uppercase;
        letter-spacing: 1.5px;
        animation: neonGlow 2s infinite ease-in-out;
        margin-bottom: 0.3rem;
    }
    .sub-banner {
        font-size: 1.05rem;
        color: #90caf9;
        font-weight: 500;
        margin-bottom: 1rem;
    }
    .update-card {
        background: linear-gradient(145deg, #161b22, #1e2631);
        border: 1px solid #00e676;
        border-left: 4px solid #00e676;
        border-radius: 10px;
        padding: 12px 15px;
        box-shadow: 0 4px 15px rgba(0, 230, 118, 0.12);
        font-size: 0.85rem;
        color: #e6edf3;
    }
    .update-header {
        display: flex;
        align-items: center;
        justify-content: space-between;
        font-weight: 700;
        color: #00e676;
        margin-bottom: 6px;
        font-size: 0.9rem;
    }
    .status-dot {
        height: 9px;
        width: 9px;
        background-color: #00e676;
        border-radius: 50%;
        display: inline-block;
        margin-right: 6px;
        animation: pulseDot 2s infinite;
    }
    .update-date {
        color: #90caf9;
        font-size: 0.78rem;
        margin-bottom: 8px;
    }
    .update-list {
        margin: 0;
        padding-left: 16px;
        color: #c9d1d9;
        line-height: 1.45;
    }
    [data-testid="stSidebar"] { display: none; }
    </style>
""", unsafe_allow_html=True)

# --- CORREÇÃO AUTOMÁTICA DE ROTAÇÃO (HORIZONTAL -> VERTICAL) ---
def pontuar_texto_os(texto):
    """Pontua o quão legível está o texto como uma Ordem de Serviço Fogás."""
    palavras_chave = [
        "ordem", "manuten", "fog", "página", "pagina",
        "solicitante", "equipamento", "descri", "relat", "centro", "servi"
    ]
    t_lower = texto.lower()
    pontos = sum(10 for p in palavras_chave if p in t_lower)
    pontos += len(re.findall(r'[a-zA-Z0-9]{3,}', texto))
    return pontos

def corrigir_orientacao_e_ler_ocr(img):
    """
    Se a imagem estiver na horizontal (paisagem), detecta automaticamente
    o ângulo correto (90° ou 270° horário) para colocá-la em pé (retrato).
    """
    largura, altura = img.size

    if altura >= largura:
        texto = pytesseract.image_to_string(img, lang='por')
        return texto, 0

    angulo_detectado = None
    try:
        osd = pytesseract.image_to_osd(img)
        match_rot = re.search(r'Rotate:\s*(\d+)', osd)
        if match_rot:
            rot = int(match_rot.group(1))
            if rot in (90, 270):
                angulo_detectado = rot
    except Exception:
        pass

    if angulo_detectado is not None:
        img_rot = img.rotate(-angulo_detectado, expand=True)
        texto = pytesseract.image_to_string(img_rot, lang='por')
        if pontuar_texto_os(texto) >= 15:
            return texto, angulo_detectado

    img_90 = img.rotate(-90, expand=True)
    texto_90 = pytesseract.image_to_string(img_90, lang='por')
    pts_90 = pontuar_texto_os(texto_90)

    img_270 = img.rotate(-270, expand=True)
    texto_270 = pytesseract.image_to_string(img_270, lang='por')
    pts_270 = pontuar_texto_os(texto_270)

    if pts_90 >= pts_270:
        return texto_90, 90
    else:
        return texto_270, 270

# --- REGRAS DE IDENTIFICAÇÃO DE ANEXO FOTOGRÁFICO E OS ---
def checar_folha_foto_ou_anexo(texto):
    """
    Identifica se a página é uma folha de foto/evidência visual sem cabeçalho de OS.
    """
    palavras_formulario = [
        "ordem", "manuten", "página", "pagina", "solicitante",
        "equipamento", "planejador", "centro", "material",
        "executante", "matrícula", "matricula", "relatório", "relatorio"
    ]
    t_lower = texto.lower()
    marcadores = sum(1 for p in palavras_formulario if p in t_lower)
    palavras_validas = re.findall(r'[A-Za-zÀ-ÿ]{3,}', texto)

    if marcadores == 0 and len(palavras_validas) < 20:
        return True
    return False

def extrair_numero_os(texto, eh_folha_foto=False):
    """
    Extrai com alta precisão o número da Ordem Fogás (9 dígitos iniciando com 3).
    """
    if eh_folha_foto:
        return None

    tem_contexto_sap = bool(re.search(
        r'(?:ordem|manuten|fog[áa]s|centro|solicitante|equipamento|planejador|p[áa]g)',
        texto, re.IGNORECASE
    ))
    if not tem_contexto_sap:
        return None

    candidatos = re.findall(r'\b(3\d{2}[\s.-]*\d{3}[\s.-]*\d{3})\b', texto)
    for c in candidatos:
        limpo = re.sub(r'\D', '', c)
        if len(limpo) == 9:
            return limpo

    cabecalho = texto[:1600]
    cabecalho_normalizado = re.sub(r'(\d)\s+(\d)', r'\1\2', cabecalho)
    cabecalho_normalizado = re.sub(r'(\d)\s+(\d)', r'\1\2', cabecalho_normalizado)
    
    match_ordem = re.search(r'(?:ordem|os|o\s*s)[\s\S]{0,120}?\b(3\d{8})\b', cabecalho_normalizado, re.IGNORECASE)
    if match_ordem:
        return match_ordem.group(1)

    match_direto = re.search(r'\b(3\d{8})\b', cabecalho_normalizado)
    if match_direto:
        return match_direto.group(1)
        
    return None

def checar_inicio_ordem(texto, eh_folha_foto=False):
    """
    Detecta se é o início de uma nova ordem (Página 1).
    """
    if eh_folha_foto:
        return False

    cabecalho = texto[:1200]
    tem_pag_1 = bool(re.search(r'p[áa]g(?:ina)?\.?\s*1\b', cabecalho, re.IGNORECASE))
    tem_solicitante = bool(re.search(r'solicitante\s*:', texto, re.IGNORECASE))
    tem_desc_ordem = bool(re.search(r'descri[çc][ãa]o\s+da\s+ordem', texto, re.IGNORECASE))
    
    return tem_pag_1 or tem_solicitante or tem_desc_ordem

# --- CABEÇALHO COM PAINEL DE ATUALIZAÇÃO NO CANTO DIREITO ---
col_titulo, col_update = st.columns([2.2, 1.1], gap="large")

with col_titulo:
    st.markdown('<div class="main-banner">🔥 Bora Randy, tem que escanear todas as ordens!</div>', unsafe_allow_html=True)
    st.markdown('<div class="sub-banner">Motor inteligente com suporte a anexos fotográficos, auto-rotação para retrato e auditoria completa.</div>', unsafe_allow_html=True)

with col_update:
    itens_html = "".join([f"<li>{item}</li>" for item in NOVIDADES_ATUALIZACAO])
    st.markdown(f"""
        <div class="update-card">
            <div class="update-header">
                <span><span class="status-dot"></span>SISTEMA ATUALIZADO</span>
                <span>{VERSAO_SISTEMA}</span>
            </div>
            <div class="update-date">🕒 Última atualização: <b>{ULTIMA_ATUALIZACAO}</b></div>
            <ul class="update-list">
                {itens_html}
            </ul>
        </div>
    """, unsafe_allow_html=True)

st.write("")
espaco_meme = st.empty()

# --- UPLOAD ---
arquivo_carregado = st.file_uploader("📂 Arraste o arquivo PDF único aqui:", type=["pdf"])

if arquivo_carregado is not None:
    if st.button("🚀 INICIAR ESCANEAMENTO CRITERIOSO", type="primary", use_container_width=True):
        INPUT_DIR = "temp_input"
        OUTPUT_DIR = "temp_output"
        ZIP_PATH = "Ordens_Separadas.zip"

        os.makedirs(INPUT_DIR, exist_ok=True)
        if os.path.exists(OUTPUT_DIR):
            shutil.rmtree(OUTPUT_DIR)
        os.makedirs(OUTPUT_DIR, exist_ok=True)

        input_pdf_path = os.path.join(INPUT_DIR, arquivo_carregado.name)
        with open(input_pdf_path, "wb") as f:
            f.write(arquivo_carregado.getbuffer())

        reader = PdfReader(input_pdf_path)
        total_pages = len(reader.pages)

        # Controles visuais
        st.markdown("### ⚙️ Monitor em Tempo Real")
        col_m1, col_m2, col_m3, col_m4 = st.columns(4)
        met_pag = col_m1.metric("Páginas Processadas", f"0 / {total_pages}")
        met_os = col_m2.metric("Ordens Extraídas", "0")
        met_foto = col_m3.metric("Folhas com Foto Anexadas", "0")
        met_rot = col_m4.metric("Corrigidas (Retrato)", "0")
        
        progress_bar = st.progress(0)
        status_text = st.empty()

        # Estruturas de controle de agrupamento
        current_os_number = None
        current_writer = None
        current_page_count = 0
        current_photo_count = 0
        total_fotos_anexadas = 0
        paginas_rotacionadas = 0
        lista_ordens = []
        contagem_nomes = {}

        def salvar_ordem_no_disco(os_num, writer_obj, qtd_pag, qtd_fotos):
            if os_num in contagem_nomes:
                contagem_nomes[os_num] += 1
                nome_final = f"{os_num}_parte{contagem_nomes[os_num]}"
            else:
                contagem_nomes[os_num] = 1
                nome_final = os_num

            caminho_saida = os.path.join(OUTPUT_DIR, f"{nome_final}.pdf")
            with open(caminho_saida, "wb") as f_out:
                writer_obj.write(f_out)

            if qtd_pag == 1:
                tipo_str = "Página Única"
            elif qtd_fotos > 0:
                tipo_str = f"Com Foto Anexo ({qtd_fotos} foto{'s' if qtd_fotos > 1 else ''})"
            else:
                tipo_str = "Múltiplas Páginas"

            lista_ordens.append({
                "Ordem de Serviço (OS)": nome_final,
                "Total de Páginas": qtd_pag,
                "Páginas de Foto": qtd_fotos,
                "Classificação": tipo_str
            })

        # --- LOOP OCR ---
        for page_num in range(total_pages):
            status_text.text(f"⚡ Analisando página {page_num + 1} de {total_pages}...")
            
            imagens = pdf2image.convert_from_path(
                input_pdf_path, 
                dpi=150, 
                first_page=page_num + 1, 
                last_page=page_num + 1
            )
            
            if imagens:
                texto_ocr, angulo_correcao = corrigir_orientacao_e_ler_ocr(imagens[0])
            else:
                texto_ocr, angulo_correcao = "", 0

            eh_folha_foto = checar_folha_foto_ou_anexo(texto_ocr)
            os_detectada = extrair_numero_os(texto_ocr, eh_folha_foto)
            inicio_confirmado = checar_inicio_ordem(texto_ocr, eh_folha_foto)

            if eh_folha_foto and current_writer is not None:
                nova_ordem_iniciou = False
            else:
                nova_ordem_iniciou = (
                    (os_detectada and os_detectada != current_os_number) or 
                    (inicio_confirmado and current_writer is not None)
                )

            if nova_ordem_iniciou:
                if current_writer and current_os_number:
                    salvar_ordem_no_disco(current_os_number, current_writer, current_page_count, current_photo_count)
                current_writer = None
                current_os_number = None
                current_page_count = 0
                current_photo_count = 0

            if current_writer is None:
                current_os_number = os_detectada if os_detectada else f"OS_DESCONHECIDA_{page_num + 1}"
                current_writer = PdfWriter()
                current_page_count = 0
                current_photo_count = 0

            pagina_pdf = reader.pages[page_num]
            if angulo_correcao != 0:
                pagina_pdf.rotate(angulo_correcao)
                paginas_rotacionadas += 1

            current_writer.add_page(pagina_pdf)
            current_page_count += 1

            if eh_folha_foto:
                current_photo_count += 1
                total_fotos_anexadas += 1

            progress_bar.progress((page_num + 1) / total_pages)
            met_pag.metric("Páginas Processadas", f"{page_num + 1} / {total_pages}")
            met_os.metric("Ordens Extraídas", str(len(lista_ordens) + (1 if current_writer else 0)))
            met_foto.metric("Folhas com Foto Anexadas", str(total_fotos_anexadas))
            met_rot.metric("Corrigidas (Retrato)", str(paginas_rotacionadas))

        if current_writer and current_os_number:
            salvar_ordem_no_disco(current_os_number, current_writer, current_page_count, current_photo_count)

        status_text.text("📦 Compactando documentos individuais...")
        with zipfile.ZipFile(ZIP_PATH, 'w', zipfile.ZIP_DEFLATED) as zipf:
            for root, _, arquivos in os.walk(OUTPUT_DIR):
                for arquivo in arquivos:
                    if arquivo.endswith('.pdf'):
                        zipf.write(os.path.join(root, arquivo), arcname=arquivo)

        status_text.empty()

        st.balloons()
        if os.path.exists("meme.jpg"):
            with espaco_meme.container():
                c1, c2, c3 = st.columns([1, 1, 1])
                with c2:
                    st.image("meme.jpg", width=340)
            time.sleep(5)
            espaco_meme.empty()

        st.success(f"🎯 Escaneamento concluído! Total de {len(lista_ordens)} ordens separadas com sucesso.")

        with open(ZIP_PATH, "rb") as fp:
            st.download_button(
                label="⬇️ BAIXAR TODAS AS ORDENS EM ZIP",
                data=fp,
                file_name="Ordens_Separadas.zip",
                mime="application/zip",
                type="primary",
                use_container_width=True
            )

        st.divider()
        st.subheader("📋 Auditoria Geral das Ordens Separadas")

        if lista_ordens:
            df = pd.DataFrame(lista_ordens)
            total_os = len(df)
            unicas = len(df[df["Total de Páginas"] == 1])
            multiplas = len(df[df["Total de Páginas"] > 1])
            com_fotos = len(df[df["Páginas de Foto"] > 0])

            c_tot, c_uni, c_mul, c_fot = st.columns(4)
            c_tot.metric("Total de Ordens", total_os)
            c_uni.metric("Ordens com 1 Página", unicas)
            c_mul.metric("Ordens com +1 Página", multiplas)
            c_fot.metric("Ordens com Fotos", com_fotos)

            st.dataframe(
                df,
                use_container_width=True,
                hide_index=True
            )
