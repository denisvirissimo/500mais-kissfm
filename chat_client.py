import json
import time
import pandas as pd
from groq import Groq

class ChatClient:

    def __init__(self, df_data, api_key, model_id):

        self.drop_columns = [
            "Artista_Origem",
            "Musica_Origem",
            "Artista_Wikidata_ID",
            "Artista_Wikidata",
            "Artista_Wiki",
            "Country",
            "Genre",
            "Musica_Wikidata_ID",
            "Musica_Wikidata",
            "Musica_Wiki",
            "Album_Single_Wikidata_ID",
            "Album_Single_Wikidata",
            "Album_Single_Wiki",
            "YT_Id",
        ]

        self.df = df_data.drop(columns=[c for c in self.drop_columns if c in df_data.columns])
        self.api_key = api_key
        self.model_id = model_id
        
        self.max_tool_iters = 5
        self.max_result_chars = 4000
    
        self.blocked_snippets = [
            "import",
            "__",
            "open(",
            "exec(",
            "eval(",
            "os.",
            "sys.",
            "subprocess",
            "to_csv",
            "to_excel",
            "to_pickle",
            "to_sql",
            "to_parquet",
            "shutil",
            "system(",
            "globals(",
            "locals(",
        ]
    
        self.tools = [
            {
                "type": "function",
                "function": {
                    "name": "consultar_dataframe",
                    "description": (
                        "Executa uma expressao pandas (Python) sobre o dataframe `df` para responder "
                        "perguntas quantitativas, filtros, agrupamentos ou ordenacoes sobre o dataset. "
                        "Use `df` e `pd`. Retorna o resultado como texto. "
                        "Exemplos: df['Artista'].value_counts().head(10) | "
                        "df[df['Ano']==2025].sort_values('Posicao').head(20) | "
                        "df.groupby('Genero').size().sort_values(ascending=False).head(10)"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "expressao": {
                                "type": "string",
                                "description": "Expressao Python valida usando `df` (e opcionalmente `pd`).",
                            }
                        },
                        "required": ["expressao"],
                    },
                },
            }
        ]

    def build_schema_summary(self):
        linhas = [f"O dataframe `df` tem {len(self.df)} linhas e as colunas:"]
        for col in self.df.columns:
            dtype = str(self.df[col].dtype)
            n_unique = self.df[col].nunique(dropna=True)
            linhas.append(f"- {col} ({dtype}, {n_unique} valores unicos)")
        amostra = self.df.head(3).to_markdown(index=False)
        linhas.append("\nAmostra de linhas:\n" + amostra)
        return "\n".join(linhas)

    def run_pandas_expression(self, expr):
        lowered = expr.lower()
        for pat in self.blocked_snippets:
            if pat in lowered:
                return f"Erro: expressao bloqueada por seguranca (contem '{pat}')."
        try:
            local_ns = {"df": self.df, "pd": pd}
            result = eval(expr, {"__builtins__": {}}, local_ns)
        except Exception as exc:
            return "Minhas respostas são limitadas, você deve fazer as perguntas certas."

        if isinstance(result, (pd.DataFrame, pd.Series)):
            text = result.head(30).to_string()
        else:
            text = str(result)

        if len(text) > self.max_result_chars:
            text = text[:self.max_result_chars] + "\n... (resultado truncado)"
        return text

    def enviar_mensagem(self, mensagens):
        client = Groq(api_key=self.api_key)
        final_text = None

        system_message = {
            "role": "system",
            "content": (
                "Você é um assistente que responde perguntas sobre um dataset de músicas em português. "
                "Sempre que precisar contar, filtrar, ordenar ou agregar dados, use a ferramenta "
                "consultar_dataframe em vez de adivinhar valores. "
                "Não responda sobre coisas que não veja referente ao dataset de músicas como, por exemplo, contas matemáticas ou outros assuntos."
                "Responda de forma direta e sempre em português.\n\n" + self.build_schema_summary()
            ),
        }

        api_messages = [system_message] + [
            {"role": m["role"], "content": m["content"]} for m in mensagens
        ]
        
        for _ in range(self.max_tool_iters):
            response = client.chat.completions.create(
                model=self.model_id,
                messages=api_messages,
                tools=self.tools,
                tool_choice="auto",
                temperature=0.2,
                max_tokens=512,
            )

            message = response.choices[0].message
            if message.tool_calls:
                api_messages.append(
                    {
                        "role": "assistant",
                        "content": message.content or "",
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.function.name,
                                    "arguments": tc.function.arguments,
                                },
                            }
                            for tc in message.tool_calls
                        ],
                    }
                )
                for tc in message.tool_calls:
                    try:
                        args = json.loads(tc.function.arguments)
                    except json.JSONDecodeError:
                        args = {}
                    expressao = args.get("expressao", "")
                    print(response)
                    print(expressao)
                    resultado = self.run_pandas_expression(expressao)
                    api_messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "name": tc.function.name,
                            "content": resultado,
                        }
                    )
                continue

            final_text = message.content or ""
            break
        else:
            final_text = "Não foi possível concluir a consulta dentro do limite de tentativas."

        return final_text
