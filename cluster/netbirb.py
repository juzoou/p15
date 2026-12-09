from dataclasses import dataclass
import json
import subprocess


@dataclass
class NetBirdPeer:
  fqdn: str
  netbird_ip: str
  status: str
  public_key: str = ""
  connection_type: str = ""
  latency: str = ""

  @property
  def is_connected(self) -> bool:
    return self.status.lower() == "connected"

  @classmethod
  def from_dict(cls, data: dict) -> "NetBirdPeer":
    return cls(
        fqdn=data.get("fqdn", ""),
        netbird_ip=data.get("netbirdIp", ""),
        status=data.get("status", "Unknown"),
        public_key=data.get("publicKey", ""),
        connection_type=data.get("connectionType", ""),
        latency=data.get("latency", ""),
    )


def get_netbird_cli_peers() -> list[NetBirdPeer]:
  """Fetches the list of peers from the local NetBird CLI as structured objects."""
  try:
    result = subprocess.run(
        ["netbird", "status", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(result.stdout)
    raw_peers = data.get("peers", {}).get("details", [])

    return [NetBirdPeer.from_dict(peer) for peer in raw_peers]

  except FileNotFoundError:
    raise RuntimeError(
        "NetBird CLI is not installed or not in PATH."
    ) from None
  except subprocess.CalledProcessError as e:
    raise RuntimeError(f"NetBird CLI error: {e.stderr.strip()}") from e
  except json.JSONDecodeError as e:
    raise RuntimeError(f"Failed to parse NetBird JSON output: {e}") from e


# Example usage:
if __name__ == "__main__":
  peers = get_netbird_cli_peers()

  for peer in peers:
    if peer.is_connected:
      print(f"[ONLINE]  {peer.fqdn} -> {peer.netbird_ip} ({peer.latency})")
    else:
      print(f"[OFFLINE] {peer.fqdn} -> {peer.netbird_ip}")
