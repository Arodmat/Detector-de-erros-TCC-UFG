import oracledb
import pandas as pd
import psycopg2
from psycopg2.extras import execute_values
import re
from datetime import datetime

oracledb.init_oracle_client(lib_dir=r"C:\Program Files\Oracle Client for Microsoft Tools\instantclient_23_0")
print(f"Modo do oracledb: {'thick' if oracledb.is_thin_mode() == False else 'thin'}")

# -----------------------------------------------------------------------------
# CONFIGURACAO DA CONEXAO COM O BANCO ORACLE (ORIGEM - SOMENTE LEITURA)
# -----------------------------------------------------------------------------

DB_USER       = "user"
DB_PASSWORD   = "password"
DB_HOST       = "host"
DB_PORT       = 1521
DB_SERVICE    = "FOLHA"

# Monta a string DSN (Data Source Name) que o oracledb precisa para conectar.
# Formato: host:porta/service_name
DSN = f"{DB_HOST}:{DB_PORT}/{DB_SERVICE}"

# -----------------------------------------------------------------------------
# CONFIGURACAO DA CONEXAO COM O POSTGRESQL LOCAL (DESTINO DOS ERROS)
# -----------------------------------------------------------------------------

PG_HOST     = "localhost"
PG_PORT     = 5432
PG_DB       = "db"
PG_USER     = "user"
PG_PASSWORD = "password"

# -----------------------------------------------------------------------------
# VARIAVEIS GLOBAIS DE CONTROLE
# -----------------------------------------------------------------------------

contador_erro_global = 0

# Mapeamento do "ID da tabela" (1 a 5) conforme a ordem definida pelo usuario.
ID_TABELA = {
    "TBCADPESSOAL":     1,
    "TBORDEMFUNCIONAL": 2,
    "TBSITFUNC":        3,
    "TBCARGO":          4,
    "TBDLOTACAO":       5,
}


# =============================================================================
#  FUNCOES AUXILIARES DE VALIDACAO
# =============================================================================

def eh_nulo(valor):

    if valor is None:
        return True

    try:
        if pd.isna(valor):
            return True
    except (TypeError, ValueError):

        pass

    if isinstance(valor, str) and valor.strip() == "":
        return True
    return False


def formatar_valor(valor):

    if eh_nulo(valor):
        return ""

    if isinstance(valor, datetime):
        return valor.strftime("%d/%m/%Y")

    if isinstance(valor, float):
        if valor.is_integer():
            return str(int(valor))
        return str(valor)

    return str(valor)


def registrar_erro(lista_erros, id_tabela, valor_relacionamento, nome_col_relacionamento,
                   num_tupla, nome_coluna, valor_erro, tipo_erro):


    global contador_erro_global
    contador_erro_global += 1


    if eh_nulo(valor_relacionamento):
        valor_rel = ""
    else:
        valor_rel = valor_relacionamento


    lista_erros.append({
        "ID do erro":             contador_erro_global,
        "ID da tabela":           id_tabela,
        nome_col_relacionamento:  valor_rel,
        "Numero da tupla":        num_tupla,
        "Nome da coluna":         nome_coluna,
        "Valor":                  formatar_valor(valor_erro),
        "Tipo de erro":           tipo_erro,
    })


def validar_data(valor, ano_min=1970, ano_max=2026):

    erros = []  # lista que vai acumular os erros desta data


    if isinstance(valor, datetime):
        ano = valor.year

        if ano < ano_min or ano > ano_max:
            erros.append(f"Data errada (ano fora do intervalo {ano_min}-{ano_max})")
        return erros


    if isinstance(valor, str):
        valor = valor.strip()

        partes = valor.split("/")
        if len(partes) != 3:
            erros.append("Data errada (formato fora de DD/MM/YYYY)")
            return erros

        dia_str, mes_str, ano_str = partes

        # --- valida ANO ---
        if not ano_str.isdigit() or len(ano_str) != 4:
            # Ex: ano com 3 digitos
            erros.append("Data errada (ano com numero de digitos invalido)")
        else:
            ano = int(ano_str)
            if ano < ano_min or ano > ano_max:
                erros.append(f"Data errada (ano fora do intervalo {ano_min}-{ano_max})")

        # --- valida MES ---
        if not mes_str.isdigit():
            erros.append("Data errada (mes nao numerico)")
        else:
            mes = int(mes_str)
            if mes < 1 or mes > 12:
                erros.append("Data errada (mes fora do intervalo 01-12)")

        # --- valida DIA ---
        if not dia_str.isdigit():
            erros.append("Data errada (dia nao numerico)")
        else:
            dia = int(dia_str)
            if dia < 1 or dia > 31:
                erros.append("Data errada (dia fora do intervalo 01-31)")

        return erros


    erros.append("Data errada (tipo de dado invalido)")
    return erros


def validar_inteiro(valor):

    if isinstance(valor, (int, float)):
        return True
    if isinstance(valor, str):
        # Tenta converter para inteiro; se nao conseguir, e invalido.
        try:
            int(valor.strip())
            return True
        except ValueError:
            return False
    return False


def detectar_duplicados_pk(df, coluna_pk):

    # ---------------------------------------------------------------
    # CASO ESPECIAL (TBCARGO): chave composta Cdg_cargo + Cdg_orgao
    # ---------------------------------------------------------------
    if coluna_pk == "CDG_CARGO" and "CDG_ORGAO" in df.columns:

        contagem = df[["CDG_CARGO", "CDG_ORGAO"]].value_counts()

        pares_duplicados = contagem[contagem > 1].index.tolist()

  
        indices_para_reportar = set()
        for cargo, orgao in pares_duplicados:
            # Mascara: linhas onde Cdg_cargo E Cdg_orgao batem com o par.
            mascara = (df["CDG_CARGO"] == cargo) & (df["CDG_ORGAO"] == orgao)
            primeiro_indice = df.index[mascara][0]
            indices_para_reportar.add(primeiro_indice)

        return indices_para_reportar

    # ---------------------------------------------------------------
    # CASO PADRAO (demais tabelas): chave primaria simples
    # ---------------------------------------------------------------

    contagem = df[coluna_pk].value_counts()
    pks_duplicadas = contagem[contagem > 1].index.tolist()

    indices_para_reportar = set()
    for pk in pks_duplicadas:

        primeiro_indice = df.index[df[coluna_pk] == pk][0]
        indices_para_reportar.add(primeiro_indice)

    return indices_para_reportar


# =============================================================================
#  FUNCOES DE VALIDACAO ESPECIFICAS DE CADA COLUNA
# =============================================================================

def validar_cpf(valor):

    if eh_nulo(valor):
        return None  # nulo e tratado separadamente
    cpf_str = str(valor).strip()

    if len(cpf_str) != 11 or not cpf_str.isdigit():
        return "Erro de digitacao (CPF deve ter 11 digitos numericos)"
    return None


def validar_sexo(valor):

    if eh_nulo(valor):
        return None
    sexo_str = str(valor).strip().upper()
    if len(sexo_str) != 1 or sexo_str not in ("M", "F", "I"):
        return "Erro de digitacao (Sexo deve ser M, F ou I)"
    return None


def validar_cor(valor):

    if eh_nulo(valor):
        return None
    cor_str = str(valor).strip()
    if not cor_str.isdigit():
        return "Erro de digitacao (Cor deve ser numerica)"
    return None


def validar_def_fisico(valor):

    if eh_nulo(valor):
        return None
    valor_str = str(valor).strip().upper()
    if valor_str not in ("N", "S"):
        return "Erro de digitacao (DEF_FISICO deve ser N ou S)"
    return None


def validar_email(valor):

    if eh_nulo(valor):
        return None
    email_str = str(valor).strip()
    # Verifica os tres criterios.
    if "@" not in email_str or "." not in email_str or len(email_str) < 15:
        return "Erro de digitacao (Email invalido - precisa de @, . e min 15 chars)"
    return None


def validar_nome(valor, nome_campo):

    if eh_nulo(valor):
        return None

    texto = str(valor).strip().replace(" ", "")

    sem_ordinais = texto.replace("º", "").replace("°", "").replace("ª", "")
    if sem_ordinais != "" and sem_ordinais.isdigit():
        return f"Erro de digitacao ({nome_campo} nao pode conter apenas numeros)"
    return None


def validar_cdg_carreira(valor):

    if eh_nulo(valor):
        return None
    try:
        # Converte para inteiro/float e verifica o numero de digitos.
        numero = float(valor)
        digitos = str(int(abs(numero)))
        if len(digitos) > 3:
            return "Erro de digitacao (Cdg_carreira excede 3 digitos)"
    except (ValueError, TypeError):
        return "Erro de digitacao (Cdg_carreira nao numerico)"
    return None


# =============================================================================
#  FUNCOES DE PROCESSAMENTO POR TABELA
# =============================================================================

def processar_tbcadpessoal(df):
    """
    Tabela 1: TBCADPESSOAL.
    PK: Cdg_ordem
    Datas: Dta_nascimento (intervalo especial 1906-2010)
    """
    erros = []                            # lista de erros desta tabela
    id_tab = ID_TABELA["TBCADPESSOAL"]    # ID = 1


    indices_dup = detectar_duplicados_pk(df, "CDG_ORDEM")


    for num_tupla, (indice, linha) in enumerate(df.iterrows(), start=1):


        valor_rel = linha["CDG_ORDEM"]
        nome_rel  = "Cdg_ordem"


        if indice in indices_dup:
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_ordem", linha["CDG_ORDEM"], "Duplicado")

        # --- CDG_ORDEM (PK) - nao pode ser nulo ---
        if eh_nulo(linha["CDG_ORDEM"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_ordem", linha["CDG_ORDEM"], "Campo nulo")
        elif not validar_inteiro(linha["CDG_ORDEM"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_ordem", linha["CDG_ORDEM"], "Tipo errado")

        # --- CDG_ORGAOORIGEM ---
        if eh_nulo(linha["CDG_ORGAOORIGEM"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_orgaoorigem", linha["CDG_ORGAOORIGEM"], "Campo nulo")
        elif not validar_inteiro(linha["CDG_ORGAOORIGEM"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_orgaoorigem", linha["CDG_ORGAOORIGEM"], "Tipo errado")

        # --- NMR_CPF ---
        if eh_nulo(linha["NMR_CPF"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Nmr_cpf", linha["NMR_CPF"], "Campo nulo")
        else:
            msg = validar_cpf(linha["NMR_CPF"])
            if msg:
                registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Nmr_cpf", linha["NMR_CPF"], msg)

        # --- NOME ---
        if eh_nulo(linha["NOME"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Nome", linha["NOME"], "Campo nulo")

        # --- DTA_NASCIMENTO ---
        # Regra especial: ano 1906-2010
        if eh_nulo(linha["DTA_NASCIMENTO"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Dta_nascimento", linha["DTA_NASCIMENTO"], "Campo nulo")
        else:

            lista_erros_data = validar_data(
                linha["DTA_NASCIMENTO"], ano_min=1906, ano_max=2010
            )
            for msg in lista_erros_data:
                registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Dta_nascimento", linha["DTA_NASCIMENTO"], msg)

        # --- SEXO ---
        if eh_nulo(linha["SEXO"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Sexo", linha["SEXO"], "Campo nulo")
        else:
            msg = validar_sexo(linha["SEXO"])
            if msg:
                registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Sexo", linha["SEXO"], msg)

        # --- COR ---
        if eh_nulo(linha["COR"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cor", linha["COR"], "Campo nulo")
        else:
            msg = validar_cor(linha["COR"])
            if msg:
                registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cor", linha["COR"], msg)

        # --- DEF_FISICO ---
        if eh_nulo(linha["DEF_FISICO"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "DEF_FISICO", linha["DEF_FISICO"], "Campo nulo")
        else:
            msg = validar_def_fisico(linha["DEF_FISICO"])
            if msg:
                registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "DEF_FISICO", linha["DEF_FISICO"], msg)

        # --- END_EMAIL ---
        if eh_nulo(linha["END_EMAIL"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "end_email", linha["END_EMAIL"], "Campo nulo")
        else:
            msg = validar_email(linha["END_EMAIL"])
            if msg:
                registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "end_email", linha["END_EMAIL"], msg)

    return erros


def processar_tbordemfuncional(df):

    erros = []
    id_tab = ID_TABELA["TBORDEMFUNCIONAL"]

    indices_dup = detectar_duplicados_pk(df, "ID")

    for num_tupla, (indice, linha) in enumerate(df.iterrows(), start=1):


        valor_rel = linha["CDG_ORDEM"]
        nome_rel  = "Cdg_ordem"


        if indice in indices_dup:
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "ID", linha["ID"], "Duplicado")

        # --- ID (PK) ---
        if eh_nulo(linha["ID"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "ID", linha["ID"], "Campo nulo")
        elif not validar_inteiro(linha["ID"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "ID", linha["ID"], "Tipo errado")

        # --- CDG_ORGAO ---
        if eh_nulo(linha["CDG_ORGAO"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_orgao", linha["CDG_ORGAO"], "Campo nulo")
        elif not validar_inteiro(linha["CDG_ORGAO"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_orgao", linha["CDG_ORGAO"], "Tipo errado")

        # --- CDG_ORDEM ---
        if eh_nulo(linha["CDG_ORDEM"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_ordem", linha["CDG_ORDEM"], "Campo nulo")
        elif not validar_inteiro(linha["CDG_ORDEM"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_ordem", linha["CDG_ORDEM"], "Tipo errado")

        # --- CDG_FUNCIONAL ---
        if eh_nulo(linha["CDG_FUNCIONAL"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_funcional", linha["CDG_FUNCIONAL"], "Campo nulo")
        elif not validar_inteiro(linha["CDG_FUNCIONAL"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_funcional", linha["CDG_FUNCIONAL"], "Tipo errado")

        # --- DTA_ADM (intervalo padrao 1970-2026) ---
        if eh_nulo(linha["DTA_ADM"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Dta_adm", linha["DTA_ADM"], "Campo nulo")
        else:
            for msg in validar_data(linha["DTA_ADM"]):
                registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Dta_adm", linha["DTA_ADM"], msg)

        # --- CDG_SITFUNC ---
        if eh_nulo(linha["CDG_SITFUNC"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_sitfunc", linha["CDG_SITFUNC"], "Campo nulo")
        elif not validar_inteiro(linha["CDG_SITFUNC"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_sitfunc", linha["CDG_SITFUNC"], "Tipo errado")

    return erros


def processar_tbsitfunc(df):

    erros = []
    id_tab = ID_TABELA["TBSITFUNC"]

    indices_dup = detectar_duplicados_pk(df, "CDG_SITFUNC")

    for num_tupla, (indice, linha) in enumerate(df.iterrows(), start=1):

        valor_rel = linha["CDG_SITFUNC"]
        nome_rel  = "Cdg_sitfunc"

        # --- duplicado (registra UMA vez por grupo; valor = conteudo da PK) ---
        if indice in indices_dup:
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_sitfunc", linha["CDG_SITFUNC"], "Duplicado")

        # --- CDG_SITFUNC (PK) ---
        if eh_nulo(linha["CDG_SITFUNC"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_sitfunc", linha["CDG_SITFUNC"], "Campo nulo")
        elif not validar_inteiro(linha["CDG_SITFUNC"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_sitfunc", linha["CDG_SITFUNC"], "Tipo errado")

        # --- NME_SITFUNC: nao pode ser APENAS numeros/ordinais ---
        if eh_nulo(linha["NME_SITFUNC"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Nme_sitfunc", linha["NME_SITFUNC"], "Campo nulo")
        else:
            msg = validar_nome(linha["NME_SITFUNC"], "Nme_sitfunc")
            if msg:
                registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Nme_sitfunc", linha["NME_SITFUNC"], msg)

        # --- STATUS ---
        if eh_nulo(linha["STATUS"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Status", linha["STATUS"], "Campo nulo")
        elif not validar_inteiro(linha["STATUS"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Status", linha["STATUS"], "Tipo errado")

    return erros


def processar_tbcargo(df):

    erros = []
    id_tab = ID_TABELA["TBCARGO"]

    indices_dup = detectar_duplicados_pk(df, "CDG_CARGO")

    for num_tupla, (indice, linha) in enumerate(df.iterrows(), start=1):

        valor_rel = linha["CDG_CARGO"]
        nome_rel  = "Cdg_cargo"

        if indice in indices_dup:
            valor_dup = f"Orgao: {formatar_valor(linha['CDG_ORGAO'])} / Cargo: {formatar_valor(linha['CDG_CARGO'])}"
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_cargo", valor_dup, "Duplicado")

        # --- CDG_ORGAO ---
        if eh_nulo(linha["CDG_ORGAO"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_orgao", linha["CDG_ORGAO"], "Campo nulo")
        elif not validar_inteiro(linha["CDG_ORGAO"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_orgao", linha["CDG_ORGAO"], "Tipo errado")

        # --- CDG_CARGO (PK) ---
        if eh_nulo(linha["CDG_CARGO"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_cargo", linha["CDG_CARGO"], "Campo nulo")
        elif not validar_inteiro(linha["CDG_CARGO"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_cargo", linha["CDG_CARGO"], "Tipo errado")

        # --- CDG_CBO ---
        if eh_nulo(linha["CDG_CBO"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_cbo", linha["CDG_CBO"], "Campo nulo")
        elif not validar_inteiro(linha["CDG_CBO"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_cbo", linha["CDG_CBO"], "Tipo errado")

        # --- CDG_CARREIRA - regra especial de 3 digitos ---
        if eh_nulo(linha["CDG_CARREIRA"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_carreira", linha["CDG_CARREIRA"], "Campo nulo")
        else:
            msg = validar_cdg_carreira(linha["CDG_CARREIRA"])
            if msg:
                registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_carreira", linha["CDG_CARREIRA"], msg)

        # --- DTA_INI_CARGO (intervalo padrao 1970-2026) ---
        if eh_nulo(linha["DTA_INI_CARGO"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Dta_ini_cargo", linha["DTA_INI_CARGO"], "Campo nulo")
        else:
            for msg in validar_data(linha["DTA_INI_CARGO"]):
                registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Dta_ini_cargo", linha["DTA_INI_CARGO"], msg)

        # --- NME_CARGO: nao pode ser APENAS numeros/ordinais ---
        if eh_nulo(linha["NME_CARGO"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Nme_cargo", linha["NME_CARGO"], "Campo nulo")
        else:
            msg = validar_nome(linha["NME_CARGO"], "Nme_cargo")
            if msg:
                registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Nme_cargo", linha["NME_CARGO"], msg)

        # --- TBCADCARGO_ID ---
        if eh_nulo(linha["TBCADCARGO_ID"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Tbcadcargo_id", linha["TBCADCARGO_ID"], "Campo nulo")
        elif not validar_inteiro(linha["TBCADCARGO_ID"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Tbcadcargo_id", linha["TBCADCARGO_ID"], "Tipo errado")

    return erros


def processar_tbdlotacao(df):
    erros = []
    id_tab = ID_TABELA["TBDLOTACAO"]

    indices_dup = detectar_duplicados_pk(df, "ID")

    for num_tupla, (indice, linha) in enumerate(df.iterrows(), start=1):


        valor_rel = linha["CDG_ORDEM"]
        nome_rel  = "Cdg_ordem"


        if indice in indices_dup:
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "ID", linha["ID"], "Duplicado")

        # --- ID (PK) ---
        if eh_nulo(linha["ID"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "ID", linha["ID"], "Campo nulo")
        elif not validar_inteiro(linha["ID"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "ID", linha["ID"], "Tipo errado")

        # --- CDG_ORGAO ---
        if eh_nulo(linha["CDG_ORGAO"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_orgao", linha["CDG_ORGAO"], "Campo nulo")
        elif not validar_inteiro(linha["CDG_ORGAO"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_orgao", linha["CDG_ORGAO"], "Tipo errado")

        # --- CDG_ORDEM ---
        if eh_nulo(linha["CDG_ORDEM"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_ordem", linha["CDG_ORDEM"], "Campo nulo")
        elif not validar_inteiro(linha["CDG_ORDEM"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_ordem", linha["CDG_ORDEM"], "Tipo errado")

        # --- DTA_CADASTRO ---
        if eh_nulo(linha["DTA_CADASTRO"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Dta_cadastro", linha["DTA_CADASTRO"], "Campo nulo")
        else:
            for msg in validar_data(linha["DTA_CADASTRO"]):
                registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Dta_cadastro", linha["DTA_CADASTRO"], msg)

        # --- DTA_INI_LOTACAO ---
        if eh_nulo(linha["DTA_INI_LOTACAO"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Dta_ini_lotacao", linha["DTA_INI_LOTACAO"], "Campo nulo")
        else:
            for msg in validar_data(linha["DTA_INI_LOTACAO"]):
                registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Dta_ini_lotacao", linha["DTA_INI_LOTACAO"], msg)

        # --- CDG_UNIDADE ---
        if eh_nulo(linha["CDG_UNIDADE"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_unidade", linha["CDG_UNIDADE"], "Campo nulo")
        elif not validar_inteiro(linha["CDG_UNIDADE"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Cdg_unidade", linha["CDG_UNIDADE"], "Tipo errado")

        # --- TBORDEMFUNCIONAL_ID ---
        if eh_nulo(linha["TBORDEMFUNCIONAL_ID"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Tbordemfuncional_id", linha["TBORDEMFUNCIONAL_ID"], "Campo nulo")
        elif not validar_inteiro(linha["TBORDEMFUNCIONAL_ID"]):
            registrar_erro(erros, id_tab, valor_rel, nome_rel, num_tupla, "Tbordemfuncional_id", linha["TBORDEMFUNCIONAL_ID"], "Tipo errado")

    return erros


# =============================================================================
#  FUNCOES PARA SALVAR OS ERROS NO POSTGRESQL LOCAL
# =============================================================================

def preparar_valor_chave(valor):

    if valor is None or valor == "":
        return None
    try:

        return int(float(valor))
    except (ValueError, TypeError):
        return None


def salvar_no_postgres(lista_erros, nome_tabela, nome_col_relacionamento, conexao_pg):


    nome_col_rel_pg = nome_col_relacionamento.lower()

    cursor = conexao_pg.cursor()

    cursor.execute(f"DROP TABLE IF EXISTS errosfolha.{nome_tabela}")


    cursor.execute(f"""
        CREATE TABLE errosfolha.{nome_tabela} (
            id_do_erro        INTEGER,
            id_da_tabela      INTEGER,
            {nome_col_rel_pg} BIGINT,
            numero_da_tupla   INTEGER,
            nome_da_coluna    TEXT,
            valor             TEXT,
            tipo_de_erro      TEXT
        )
    """)

    linhas = [
        (
            erro["ID do erro"],
            erro["ID da tabela"],
            preparar_valor_chave(erro[nome_col_relacionamento]),
            erro["Numero da tupla"],
            erro["Nome da coluna"],
            erro["Valor"],
            erro["Tipo de erro"],
        )
        for erro in lista_erros
    ]

    if linhas:
        execute_values(cursor, f"""
            INSERT INTO errosfolha.{nome_tabela}
                (id_do_erro, id_da_tabela, {nome_col_rel_pg},
                 numero_da_tupla, nome_da_coluna, valor, tipo_de_erro)
            VALUES %s
        """, linhas)

    conexao_pg.commit()
    cursor.close()
    print(f"  -> Tabela errosfolha.{nome_tabela} atualizada com {len(linhas)} erro(s).")


def salvar_resumo_tabelas(resumos, conexao_pg):
    cursor = conexao_pg.cursor()

    cursor.execute("DROP TABLE IF EXISTS errosfolha.resumo_tabelas")

    cursor.execute("""
        CREATE TABLE errosfolha.resumo_tabelas (
            id_da_tabela          INTEGER,
            nome_tabela           TEXT,
            total_linhas          INTEGER,
            total_tuplas_com_erro INTEGER,
            total_erros           INTEGER,
            data_execucao         TIMESTAMP
        )
    """)

    agora = datetime.now()

    linhas = [
        (
            r["id_da_tabela"],
            r["nome_tabela"],
            r["total_linhas"],
            r["total_tuplas_com_erro"],
            r["total_erros"],
            agora,
        )
        for r in resumos
    ]

    if linhas:
        execute_values(cursor, """
            INSERT INTO errosfolha.resumo_tabelas
                (id_da_tabela, nome_tabela, total_linhas,
                 total_tuplas_com_erro, total_erros, data_execucao)
            VALUES %s
        """, linhas)

    conexao_pg.commit()
    cursor.close()
    print(f"  -> Tabela errosfolha.resumo_tabelas atualizada com {len(linhas)} linha(s).")


# =============================================================================
#  FLUXO PRINCIPAL
# =============================================================================

def main():

    print("Conectando ao banco Oracle...")


    with oracledb.connect(user=DB_USER, password=DB_PASSWORD, dsn=DSN) as conexao:
        print("Conexao Oracle estabelecida com sucesso.\n")

        print("Conectando ao PostgreSQL local...")
        conexao_pg = psycopg2.connect(
            host=PG_HOST, port=PG_PORT, dbname=PG_DB,
            user=PG_USER, password=PG_PASSWORD
        )
        print("Conexao PostgreSQL estabelecida.\n")


        cursor_pg = conexao_pg.cursor()
        cursor_pg.execute("CREATE SCHEMA IF NOT EXISTS errosfolha")
        conexao_pg.commit()
        cursor_pg.close()

        resumos_tabelas = []

        # ---- TABELA 1: TBCADPESSOAL ----
        print("Lendo TBCADPESSOAL...")
        sql_1 = """
            SELECT Cdg_ordem, Cdg_orgaoorigem, Nmr_cpf, Nome,
                   Dta_nascimento, Sexo, Cor, DEF_FISICO, end_email
            FROM USISTEMA.TBCADPESSOAL
        """
        df1 = pd.read_sql(sql_1, conexao)

        df1.columns = [c.upper() for c in df1.columns]
        print(f"  {len(df1)} linhas lidas. Processando validacoes...")
        erros_1 = processar_tbcadpessoal(df1)
        salvar_no_postgres(erros_1, "erros_tbcadpessoal", "Cdg_ordem", conexao_pg)
        # <-- NOVO: guarda o resumo desta tabela para gravar no final.
        resumos_tabelas.append({
            "id_da_tabela": ID_TABELA["TBCADPESSOAL"],
            "nome_tabela": "TBCADPESSOAL",
            "total_linhas": len(df1),
            "total_tuplas_com_erro": len({e["Numero da tupla"] for e in erros_1}),
            "total_erros": len(erros_1),
        })

        # ---- TABELA 2: TBORDEMFUNCIONAL ----
        print("\nLendo TBORDEMFUNCIONAL...")
        sql_2 = """
            SELECT ID, Cdg_orgao, Cdg_ordem, Cdg_funcional,
                   Dta_adm, Cdg_sitfunc
            FROM USISTEMA.TBORDEMFUNCIONAL
        """
        df2 = pd.read_sql(sql_2, conexao)
        df2.columns = [c.upper() for c in df2.columns]
        print(f"  {len(df2)} linhas lidas. Processando validacoes...")
        erros_2 = processar_tbordemfuncional(df2)
        salvar_no_postgres(erros_2, "erros_tbordemfuncional", "Cdg_ordem", conexao_pg)
        # <-- NOVO
        resumos_tabelas.append({
            "id_da_tabela": ID_TABELA["TBORDEMFUNCIONAL"],
            "nome_tabela": "TBORDEMFUNCIONAL",
            "total_linhas": len(df2),
            "total_tuplas_com_erro": len({e["Numero da tupla"] for e in erros_2}),
            "total_erros": len(erros_2),
        })

        # ---- TABELA 3: TBSITFUNC ----
        print("\nLendo TBSITFUNC...")
        sql_3 = """
            SELECT Cdg_sitfunc, Nme_sitfunc, Status
            FROM USISTEMA.TBSITFUNC
        """
        df3 = pd.read_sql(sql_3, conexao)
        df3.columns = [c.upper() for c in df3.columns]
        print(f"  {len(df3)} linhas lidas. Processando validacoes...")
        erros_3 = processar_tbsitfunc(df3)
        salvar_no_postgres(erros_3, "erros_tbsitfunc", "Cdg_sitfunc", conexao_pg)
        # <-- NOVO
        resumos_tabelas.append({
            "id_da_tabela": ID_TABELA["TBSITFUNC"],
            "nome_tabela": "TBSITFUNC",
            "total_linhas": len(df3),
            "total_tuplas_com_erro": len({e["Numero da tupla"] for e in erros_3}),
            "total_erros": len(erros_3),
        })

        # ---- TABELA 4: TBCARGO ----
        print("\nLendo TBCARGO...")
        sql_4 = """
            SELECT Cdg_orgao, Cdg_cargo, Cdg_cbo, Cdg_carreira,
                   Dta_ini_cargo, Nme_cargo, Tbcadcargo_id
            FROM USISTEMA.TBCARGO
        """
        df4 = pd.read_sql(sql_4, conexao)
        df4.columns = [c.upper() for c in df4.columns]
        print(f"  {len(df4)} linhas lidas. Processando validacoes...")
        erros_4 = processar_tbcargo(df4)
        salvar_no_postgres(erros_4, "erros_tbcargo", "Cdg_cargo", conexao_pg)

        resumos_tabelas.append({
            "id_da_tabela": ID_TABELA["TBCARGO"],
            "nome_tabela": "TBCARGO",
            "total_linhas": len(df4),
            "total_tuplas_com_erro": len({e["Numero da tupla"] for e in erros_4}),
            "total_erros": len(erros_4),
        })

        # ---- TABELA 5: TBDLOTACAO ----
        print("\nLendo TBDLOTACAO...")
        sql_5 = """
            SELECT ID, Cdg_orgao, Cdg_ordem, Dta_cadastro,
                   Dta_ini_lotacao, Cdg_unidade, Tbordemfuncional_id
            FROM USISTEMA.TBDLOTACAO
        """
        df5 = pd.read_sql(sql_5, conexao)
        df5.columns = [c.upper() for c in df5.columns]
        print(f"  {len(df5)} linhas lidas. Processando validacoes...")
        erros_5 = processar_tbdlotacao(df5)
        salvar_no_postgres(erros_5, "erros_tbdlotacao", "Cdg_ordem", conexao_pg)
        # <-- NOVO
        resumos_tabelas.append({
            "id_da_tabela": ID_TABELA["TBDLOTACAO"],
            "nome_tabela": "TBDLOTACAO",
            "total_linhas": len(df5),
            "total_tuplas_com_erro": len({e["Numero da tupla"] for e in erros_5}),
            "total_erros": len(erros_5),
        })


        print("\nGravando resumo geral das tabelas...")
        salvar_resumo_tabelas(resumos_tabelas, conexao_pg)


        conexao_pg.close()

    print("\n=== PROCESSAMENTO CONCLUIDO ===")
    print(f"Total de erros registrados em todas as tabelas: {contador_erro_global}")
    print("Os erros foram gravados no esquema 'errosfolha' do PostgreSQL local.")



if __name__ == "__main__":
    main()