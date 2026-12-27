"""Servidor MCP fino (stdio, JSON-RPC, so stdlib) sobre a CLI --json.

Nao e um segundo caminho de escrita: cada ferramenta chama a mesma Cli que o
terminal chama, entao a porta continua unica e as recusas dela valem igual.
Transporte: uma mensagem JSON por linha em stdin/stdout, como manda o MCP
sobre stdio. Uso: `python3 -m memoro mcp` ou `python3 -m memoro.mcp`.
"""
from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

from memoro.cli import Cli

VERSAO_PROTOCOLO = "2025-03-26"
VERSAO_SERVIDOR = "0.1.0"


def _texto(descricao):
    return {"type": "string", "description": descricao}


def _lista_de_texto(descricao):
    return {"type": "array", "items": {"type": "string"}, "description": descricao}


FERRAMENTAS = [
    {
        "name": "memoro_add",
        "description": "Write a new durable fact through the write gate. The gate refuses "
                       "secrets, near-duplicates and empty links; a refusal comes back "
                       "as a tool error saying what to do instead.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "area": _texto("existing area, e.g. casa"),
                "name": _texto("fact name, lowercase slug"),
                "description": _texto("one-line description"),
                "body": _texto("fact body in markdown"),
                "uses": _lista_de_texto("ids this fact uses"),
                "scope": _lista_de_texto("scopes this fact belongs to"),
                "new_anyway": {"type": "boolean",
                               "description": "write even if a similar fact exists"},
            },
            "required": ["area", "name", "description", "body"],
        },
    },
    {
        "name": "memoro_recall",
        "description": "Recall facts for a lens or scope, with children and inherited "
                       "facts. With list_lenses, lists the available lenses instead.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "lens": _texto("lens name"),
                "scope": _texto("scope, comma-separated for several"),
                "hops": {"type": "integer", "description": "graph hops from the scope"},
                "list_lenses": {"type": "boolean", "description": "list lenses and stop"},
            },
        },
    },
    {
        "name": "memoro_show",
        "description": "Show one fact by id or unambiguous reference.",
        "inputSchema": {
            "type": "object",
            "properties": {"ref": _texto("fact id, e.g. casa/fogao")},
            "required": ["ref"],
        },
    },
    {
        "name": "memoro_ls",
        "description": "List facts, optionally under one area.",
        "inputSchema": {
            "type": "object",
            "properties": {"area": _texto("area to list under")},
        },
    },
    {
        "name": "memoro_doctor",
        "description": "Check every fact file against the event log and git. "
                       "Findings are a normal result, not a tool error.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


class ServidorMcp:
    def __init__(self, raiz, usuario="mcp", ambiente=None):
        self._raiz = Path(raiz)
        self._usuario = usuario
        self._ambiente = dict(ambiente or {})

    # transporte
    def servir(self, entrada, saida):
        for linha in entrada:
            linha = linha.strip()
            if not linha:
                continue
            try:
                pedido = json.loads(linha)
            except ValueError:
                resposta = self._erro(None, -32700, "parse error")
            else:
                resposta = self.atender(pedido)
            if resposta is not None:
                saida.write(json.dumps(resposta, ensure_ascii=False) + "\n")
                saida.flush()

    def atender(self, pedido):
        if not isinstance(pedido, dict) or pedido.get("jsonrpc") != "2.0":
            return self._erro(None, -32600, "invalid request")
        metodo = pedido.get("method", "")
        ident = pedido.get("id")
        if ident is None:  # notificacao: sem resposta
            return None
        params = pedido.get("params") or {}
        if metodo == "initialize":
            return self._resultado(ident, {
                "protocolVersion": params.get("protocolVersion") or VERSAO_PROTOCOLO,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "memoro", "version": VERSAO_SERVIDOR},
            })
        if metodo == "ping":
            return self._resultado(ident, {})
        if metodo == "tools/list":
            return self._resultado(ident, {"tools": FERRAMENTAS})
        if metodo == "tools/call":
            return self._resultado(ident, self._chamar(params))
        return self._erro(ident, -32601, "method not found: %s" % metodo)

    # ferramentas: tudo passa pela Cli --json, a porta nao ganha atalho
    def _chamar(self, params):
        nome = params.get("name", "")
        args = params.get("arguments") or {}
        try:
            argv, entrada, erro_e_resultado = self._traduzir(nome, args)
        except (KeyError, TypeError, ValueError) as exc:
            return self._erro_de_ferramenta("invalid arguments for %s: %s" % (nome, exc))
        codigo, dados, erro = self._cli(argv, entrada)
        if codigo != 0 and not erro_e_resultado:
            detalhe = ""
            if isinstance(dados, dict) and dados.get("motivo"):
                detalhe = dados["motivo"]
            return self._erro_de_ferramenta((erro.strip() or detalhe or "exit %d" % codigo))
        return {
            "content": [{"type": "text", "text": json.dumps(dados, ensure_ascii=False)}],
            "structuredContent": dados,
            "isError": False,
        }

    def _traduzir(self, nome, args):
        """(argv da Cli, corpo pro stdin, codigo != 0 ainda e resultado)"""
        if nome == "memoro_add":
            argv = ["add", args["area"], args["name"], "--desc", args["description"]]
            if args.get("uses"):
                argv += ["--uses", ",".join(args["uses"])]
            if args.get("scope"):
                argv += ["--scope", ",".join(args["scope"])]
            if args.get("new_anyway"):
                argv.append("--new-anyway")
            return argv, args["body"], False
        if nome == "memoro_recall":
            argv = ["recall"]
            if args.get("list_lenses"):
                argv.append("--list-lenses")
            if args.get("lens"):
                argv += ["--lens", args["lens"]]
            if args.get("scope"):
                argv += ["--scope", args["scope"]]
            if args.get("hops") is not None:
                argv += ["--saltos", str(int(args["hops"]))]
            return argv, "", False
        if nome == "memoro_show":
            return ["show", args["ref"]], "", False
        if nome == "memoro_ls":
            argv = ["ls"]
            if args.get("area"):
                argv.append(args["area"])
            return argv, "", False
        if nome == "memoro_doctor":
            return ["doutor"], "", True  # achado do doutor sai com codigo 1 e e resultado
        raise ValueError("unknown tool: %s" % nome)

    def _cli(self, argv, entrada):
        ambiente = dict(self._ambiente)
        ambiente["MEMORO_HOME"] = str(self._raiz)
        ambiente.setdefault("USER", self._usuario)
        saida, erro = io.StringIO(), io.StringIO()
        codigo = Cli(entrada=io.StringIO(entrada), saida=saida, erro=erro,
                     ambiente=ambiente).executar(list(argv) + ["--json"])
        texto = saida.getvalue().strip()
        try:
            dados = json.loads(texto) if texto else None
        except ValueError:
            dados = texto
        return codigo, dados, erro.getvalue()

    def _erro_de_ferramenta(self, mensagem):
        return {
            "content": [{"type": "text", "text": mensagem}],
            "isError": True,
        }

    @staticmethod
    def _resultado(ident, resultado):
        return {"jsonrpc": "2.0", "id": ident, "result": resultado}

    @staticmethod
    def _erro(ident, codigo, mensagem):
        return {"jsonrpc": "2.0", "id": ident,
                "error": {"code": codigo, "message": mensagem}}


def main():
    casa = os.environ.get("MEMORO_HOME")
    raiz = Path(casa) if casa else Path(os.environ["HOME"]) / "memoro"
    servidor = ServidorMcp(raiz, usuario=os.environ.get("USER") or "mcp",
                           ambiente=os.environ)
    try:
        servidor.servir(sys.stdin, sys.stdout)
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
