"""Servidor MCP fino sobre a CLI --json: a porta continua sendo a unica escrita."""
from __future__ import annotations

import io
import json
import unittest

from memoro.mcp import ServidorMcp
from tests.apoio import ComRaiz


class TestMcp(ComRaiz):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.cli("init")[0], 0)
        self.servidor = ServidorMcp(self.raiz, usuario="teste")

    def pedir(self, metodo, params=None, ident=1):
        pedido = {"jsonrpc": "2.0", "id": ident, "method": metodo}
        if params is not None:
            pedido["params"] = params
        return self.servidor.atender(pedido)

    def chamar(self, nome, argumentos=None):
        resposta = self.pedir("tools/call", {"name": nome, "arguments": argumentos or {}})
        return resposta["result"]

    def test_initialize_e_tools_list(self):
        resposta = self.pedir("initialize", {"protocolVersion": "2025-03-26"})
        self.assertEqual(resposta["result"]["serverInfo"]["name"], "memoro")
        self.assertEqual(resposta["result"]["protocolVersion"], "2025-03-26")
        nomes = [f["name"] for f in self.pedir("tools/list")["result"]["tools"]]
        self.assertEqual(
            nomes,
            ["memoro_add", "memoro_recall", "memoro_show", "memoro_ls", "memoro_doctor"],
        )
        for ferramenta in self.pedir("tools/list")["result"]["tools"]:
            self.assertEqual(ferramenta["inputSchema"]["type"], "object")

    def test_add_show_ls_recall_doctor(self):
        resultado = self.chamar("memoro_add", {
            "area": "casa", "name": "fogao", "description": "fogao de quatro bocas",
            "body": "acende com isqueiro\n",
        })
        self.assertFalse(resultado["isError"])
        self.assertEqual(resultado["structuredContent"]["id"], "casa/fogao")

        resultado = self.chamar("memoro_show", {"ref": "casa/fogao"})
        self.assertEqual(resultado["structuredContent"]["descricao"], "fogao de quatro bocas")
        self.assertIn("isqueiro", resultado["structuredContent"]["corpo"])

        resultado = self.chamar("memoro_ls", {"area": "casa"})
        self.assertIn("casa/fogao", [f["id"] for f in resultado["structuredContent"]])

        resultado = self.chamar("memoro_recall", {"scope": "casa"})
        self.assertIn("casa/fogao", [i["id"] for i in resultado["structuredContent"]["itens"]])

        resultado = self.chamar("memoro_doctor")
        self.assertFalse(resultado["isError"])
        self.assertTrue(resultado["structuredContent"]["limpo"])

    def test_recusa_da_porta_vira_erro_da_ferramenta(self):
        segredo = "sk-" + "a1B2c3D4" * 4
        resultado = self.chamar("memoro_add", {
            "area": "casa", "name": "chave", "description": "guarda a chave",
            "body": "token: %s\n" % segredo,
        })
        self.assertTrue(resultado["isError"])
        self.assertFalse((self.raiz / "areas" / "casa" / "chave.md").exists())

    def test_fato_ausente_e_metodo_desconhecido(self):
        resultado = self.chamar("memoro_show", {"ref": "casa/fantasma"})
        self.assertTrue(resultado["isError"])
        resposta = self.pedir("metodo/que-nao-existe")
        self.assertEqual(resposta["error"]["code"], -32601)
        resposta = self.chamar("memoro_inexistente")
        self.assertTrue(resposta["isError"])

    def test_notificacao_nao_responde_e_stdio_e_json_por_linha(self):
        self.assertIsNone(self.servidor.atender(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}))
        entrada = io.StringIO(
            json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}) + "\n"
            + "isto nao e json\n"
        )
        saida = io.StringIO()
        self.servidor.servir(entrada, saida)
        linhas = [json.loads(linha) for linha in saida.getvalue().splitlines()]
        self.assertEqual(linhas[0], {"jsonrpc": "2.0", "id": 7, "result": {}})
        self.assertEqual(linhas[1]["error"]["code"], -32700)


if __name__ == "__main__":
    unittest.main()
