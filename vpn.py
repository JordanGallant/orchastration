from flask import Flask, request, jsonify, send_file
from flask_cors import CORS
import os
import subprocess
import tempfile
import shutil
import logging
import time

app = Flask(__name__)
CORS(app)

# Set up logging
logging.basicConfig(level=logging.DEBUG)
logger = logging.getLogger(__name__)

# Configuration
OPENVPN_DIR = "/etc/openvpn"
EASY_RSA_DIR = "/etc/openvpn/easy-rsa"
SERVER_IP = "172.21.127.47"
SERVER_PORT = "1194"
CA_PASSPHRASE = "vpns"  # Store CA passphrase - consider using environment variable in production

def setup_directories():
    """Ensure required directories exist"""
    try:
        os.makedirs("/tmp/vpn-configs", exist_ok=True)
        logger.info("Created/verified /tmp/vpn-configs directory")
        return True
    except Exception as e:
        logger.error(f"Failed to create directories: {e}")
        return False

def check_easy_rsa_setup():
    """Check if easy-rsa is properly set up"""
    try:
        # Check if easy-rsa directory exists
        if not os.path.exists(EASY_RSA_DIR):
            logger.error(f"Easy-RSA directory not found: {EASY_RSA_DIR}")
            return False
        
        # Check if easyrsa script exists
        easyrsa_script = os.path.join(EASY_RSA_DIR, "easyrsa")
        if not os.path.exists(easyrsa_script):
            logger.error(f"easyrsa script not found: {easyrsa_script}")
            return False
        
        # Check if PKI is initialized
        pki_dir = os.path.join(EASY_RSA_DIR, "pki")
        if not os.path.exists(pki_dir):
            logger.error(f"PKI not initialized. Run: cd {EASY_RSA_DIR} && ./easyrsa init-pki")
            return False
        
        # Check for CA certificate
        ca_cert = os.path.join(EASY_RSA_DIR, "pki", "ca.crt")
        if not os.path.exists(ca_cert):
            logger.error("CA certificate not found. Run: ./easyrsa build-ca")
            return False
        
        logger.info("Easy-RSA setup verified")
        return True
    except Exception as e:
        logger.error(f"Error checking easy-rsa setup: {e}")
        return False

def generate_client_cert(user_id):
    """Generate client certificate and key"""
    try:
        logger.info(f"Generating certificate for user: {user_id}")
        
        # Check if certificate already exists
        cert_path = os.path.join(EASY_RSA_DIR, "pki", "issued", f"{user_id}.crt")
        if os.path.exists(cert_path):
            logger.info(f"Certificate already exists for {user_id}")
            return True
        
        # Change to easy-rsa directory
        original_cwd = os.getcwd()
        os.chdir(EASY_RSA_DIR)
        
        try:
            # Method 1: Try with batch mode first (no interaction needed)
            cmd = ["./easyrsa", "--batch", "build-client-full", user_id, "nopass"]
            logger.info(f"Running command (batch mode): {' '.join(cmd)}")
            
            # Set environment variable for CA passphrase
            env = os.environ.copy()
            env['EASYRSA_PASSIN'] = f'pass:{CA_PASSPHRASE}'
            env['EASYRSA_PASSOUT'] = f'pass:{CA_PASSPHRASE}'
            
            result = subprocess.run(
                cmd, 
                stdout=subprocess.PIPE, 
                stderr=subprocess.PIPE, 
                timeout=60,
                universal_newlines=True,
                env=env
            )
            
            logger.info(f"Command stdout: {result.stdout}")
            if result.stderr:
                logger.warning(f"Command stderr: {result.stderr}")
            
            # If batch mode failed, try interactive mode with input
            if result.returncode != 0:
                logger.info("Batch mode failed, trying interactive mode with passphrase input")
                cmd = ["./easyrsa", "build-client-full", user_id, "nopass"]
                logger.info(f"Running command (interactive): {' '.join(cmd)}")
                
                # Provide the CA passphrase via stdin
                ca_passphrase_input = f"{CA_PASSPHRASE}\n"
                
                result = subprocess.run(
                    cmd, 
                    input=ca_passphrase_input,
                    stdout=subprocess.PIPE, 
                    stderr=subprocess.PIPE, 
                    timeout=60,
                    universal_newlines=True
                )
                
                logger.info(f"Interactive command stdout: {result.stdout}")
                if result.stderr:
                    logger.warning(f"Interactive command stderr: {result.stderr}")
            
            if result.returncode != 0:
                logger.error(f"Certificate generation failed with return code {result.returncode}")
                logger.error(f"Full stderr: {result.stderr}")
                logger.error(f"Full stdout: {result.stdout}")
                return False
                
            # Verify the certificate was created
            if not os.path.exists(cert_path):
                logger.error("Certificate file was not created")
                return False
                
            logger.info(f"Successfully generated certificate for {user_id}")
            return True
            
        finally:
            os.chdir(original_cwd)
            
    except subprocess.TimeoutExpired:
        logger.error(f"Certificate generation timed out for {user_id}")
        return False
    except Exception as e:
        logger.error(f"Exception in cert generation: {e}")
        return False

def create_client_config(user_id):
    """Create OpenVPN client config file"""
    config_template = f"""client
dev tun
proto udp
remote {SERVER_IP} {SERVER_PORT}
resolv-retry infinite
nobind
persist-key
persist-tun
remote-cert-tls server
cipher AES-256-CBC
verb 3
"""
    
    try:
        logger.info(f"Creating config for user: {user_id}")
        
        # File paths
        ca_path = os.path.join(EASY_RSA_DIR, "pki", "ca.crt")
        cert_path = os.path.join(EASY_RSA_DIR, "pki", "issued", f"{user_id}.crt")
        key_path = os.path.join(EASY_RSA_DIR, "pki", "private", f"{user_id}.key")
        
        # Check if all files exist
        for file_path in [ca_path, cert_path, key_path]:
            if not os.path.exists(file_path):
                logger.error(f"Required file not found: {file_path}")
                return None
        
        # Read certificate files
        with open(ca_path, 'r') as f:
            ca_crt = f.read()
        with open(cert_path, 'r') as f:
            client_crt = f.read()
        with open(key_path, 'r') as f:
            client_key = f.read()
        
        # Create inline config
        inline_config = config_template + f"""
<ca>
{ca_crt}</ca>

<cert>
{client_crt}</cert>

<key>
{client_key}</key>
"""
        
        # Save config file
        config_path = f"/tmp/vpn-configs/{user_id}.ovpn"
        with open(config_path, 'w') as f:
            f.write(inline_config)
        
        logger.info(f"Config file created: {config_path}")
        return config_path
        
    except Exception as e:
        logger.error(f"Error creating config: {e}")
        return None

@app.route('/generate-vpn', methods=['POST'])
def generate_vpn():
    start_time = time.time()
    try:
        logger.info("Received VPN generation request")
        data = request.json
        user_id = data.get('user_id')
        
        if not user_id:
            logger.error("No user_id provided")
            return jsonify({'error': 'User ID is required'}), 400
        
        # Sanitize user_id (only alphanumeric and underscore)
        import re
        if not re.match(r'^[a-zA-Z0-9_]+$', user_id):
            logger.error(f"Invalid user_id format: {user_id}")
            return jsonify({'error': 'Invalid user ID format'}), 400
        
        logger.info(f"Processing request for user_id: {user_id}")
        
        # Check system setup
        if not check_easy_rsa_setup():
            logger.error("Easy-RSA setup check failed")
            return jsonify({'error': 'VPN system not properly configured'}), 500
        
        if not setup_directories():
            logger.error("Directory setup failed")
            return jsonify({'error': 'Failed to setup directories'}), 500
        
        # Generate client certificate
        logger.info("Starting certificate generation")
        if not generate_client_cert(user_id):
            logger.error("Certificate generation failed")
            return jsonify({'error': 'Failed to generate certificate'}), 500
        
        # Create client config
        logger.info("Creating client config")
        config_path = create_client_config(user_id)
        if not config_path:
            logger.error("Config creation failed")
            return jsonify({'error': 'Failed to create config'}), 500
        
        # Verify config file exists and has content
        if not os.path.exists(config_path) or os.path.getsize(config_path) == 0:
            logger.error("Config file is empty or doesn't exist")
            return jsonify({'error': 'Generated config file is invalid'}), 500
        
        logger.info(f"Request completed successfully in {time.time() - start_time:.2f} seconds")
        
        # Return the config file
        return send_file(
            config_path,
            as_attachment=True,
            download_name=f'vpn-config-{user_id}.ovpn',
            mimetype='application/x-openvpn-profile'
        )
        
    except Exception as e:
        logger.error(f"Unexpected error in generate_vpn: {e}")
        return jsonify({'error': f'Internal server error: {str(e)}'}), 500

@app.route('/health', methods=['GET'])
def health():
    return jsonify({
        'status': 'healthy',
        'easy_rsa_setup': check_easy_rsa_setup()
    })

@app.route('/debug', methods=['GET'])
def debug():
    """Debug endpoint to check system status"""
    return jsonify({
        'easy_rsa_dir': EASY_RSA_DIR,
        'easy_rsa_exists': os.path.exists(EASY_RSA_DIR),
        'easyrsa_script_exists': os.path.exists(os.path.join(EASY_RSA_DIR, "easyrsa")),
        'pki_exists': os.path.exists(os.path.join(EASY_RSA_DIR, "pki")),
        'ca_exists': os.path.exists(os.path.join(EASY_RSA_DIR, "pki", "ca.crt")),
        'temp_dir_exists': os.path.exists("/tmp/vpn-configs")
    })

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)