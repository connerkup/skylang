import * as vscode from "vscode";
import {
  LanguageClient,
  LanguageClientOptions,
  ServerOptions,
} from "vscode-languageclient/node";

let client: LanguageClient | undefined;

export function activate(context: vscode.ExtensionContext): void {
  const cfg = vscode.workspace.getConfiguration("skylang");
  const cmd = cfg.get<string>("executablePath", "skylang");
  const noZ3 = cfg.get<boolean>("noZ3", false);
  const useNativeLsp = cfg.get<boolean>("useNativeLsp", false);
  const args = useNativeLsp ? ["lsp", "--native"] : noZ3 ? ["lsp", "--no-z3"] : ["lsp"];

  const serverOptions: ServerOptions = {
    command: cmd,
    args,
  };

  const clientOptions: LanguageClientOptions = {
    documentSelector: [
      { scheme: "file", language: "loom" },
      { scheme: "file", language: "forge" },
    ],
  };

  client = new LanguageClient(
    "skylang",
    "SkyLang Language Server",
    serverOptions,
    clientOptions
  );
  client.start();
  context.subscriptions.push({
    dispose: () => {
      if (client) {
        void client.stop();
      }
    },
  });
}

export function deactivate(): Thenable<void> | undefined {
  if (!client) {
    return undefined;
  }
  return client.stop();
}
