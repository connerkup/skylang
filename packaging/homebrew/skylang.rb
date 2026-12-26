class Skylang < Formula
  desc "Zero-dependency verified Loom compiler, proof verifier, LSP, and MCP CLI"
  homepage "https://learn.skylang.dev"
  version "1.7.0"
  license "MIT"

  on_macos do
    on_arm do
      url "https://github.com/connerkup/skylang/releases/download/v#{version}/skylang-darwin-arm64.tar.gz"
    end
  end

  on_linux do
    on_intel do
      url "https://github.com/connerkup/skylang/releases/download/v#{version}/skylang-linux-x86_64-musl.tar.gz"
    end
  end

  def install
    bin.install "skylang"
  end

  test do
    assert_match "skylang #{version}", shell_output("#{bin}/skylang --version")
  end
end
