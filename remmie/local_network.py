"""DNS-free local HTTPS endpoints; no router discovery or trust-store writes."""
import ipaddress
import socket
from pathlib import Path

CGNAT=ipaddress.ip_network('100.64.0.0/10')

def private_ipv4(value):
    try:address=ipaddress.ip_address(value)
    except ValueError:return False
    return (address.version==4 and not address.is_unspecified and not address.is_multicast
            and (address.is_private or address.is_loopback or address in CGNAT))

def uses_local(config):
    network=config['network'];name=network['hostname'].strip().lower()
    return network.get('mode','public')!='tailscale' and (not name or name=='localhost' or private_ipv4(name))

def automatic_address():
    # UDP connect selects a route without sending data or performing a DNS query.
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as probe:
            probe.connect(('192.0.2.1',9));address=probe.getsockname()[0]
        if private_ipv4(address):return address
    except OSError:pass
    return '127.0.0.1'

def address(config):
    value=config['network']['hostname'].strip().lower()
    if value=='localhost':return '127.0.0.1'
    if not value:return automatic_address()
    if private_ipv4(value):return str(ipaddress.ip_address(value))
    raise ValueError('Choose a LAN/private IPv4 address, or leave the address blank for automatic LAN access')

def ca_file(state):
    return Path(state)/'certificates/pki/authorities/local/root.crt'

def export_certificate(state,destination):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes,serialization
    source=ca_file(state)
    if not source.is_file():raise ValueError('Start sharing in LAN or Tailscale mode once to generate this host\'s private HTTPS certificate')
    certificate=x509.load_pem_x509_certificate(source.read_bytes())
    destination=Path(destination)
    if destination.resolve().is_relative_to((Path(state)/'certificates').resolve()):
        raise ValueError('Choose an export location outside the local certificate storage')
    destination.write_bytes(certificate.public_bytes(serialization.Encoding.DER))
    return certificate.fingerprint(hashes.SHA256()).hex()
