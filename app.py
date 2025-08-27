import json
import subprocess
import time
from flask import Flask, jsonify, request
from flask_cors import CORS
import re
import os
from pathlib import Path


app = Flask(__name__)
CORS(app)

@app.route('/start-lab', methods=['POST'])
def start_lab():
   """Start a new LXD lab container with static IP"""
   try:
       data = request.get_json()
       box_id = data.get('box_id')
       
       if not box_id:
           return jsonify({'success': False, 'error': 'box_id is required'}), 400
       
       template_name = f"lab-{box_id}"
       container_name = f"lab-{box_id}-{int(time.time())}"
       static_ip = f"10.163.168.1{box_id}"
       
       # Launch container
       subprocess.run([
           'lxc', 'launch', template_name, container_name
       ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, 
          universal_newlines=True, check=True)
       
       # Set static IP
       subprocess.run([
            'lxc', 'config', 'device', 'add', container_name, 'eth0', 'nic',
            'nictype=bridged', 'parent=lxdbr0', f'ipv4.address={static_ip}'
        ], check=True)
       
       # Restart to apply network config
       subprocess.run(['lxc', 'restart', container_name], check=True)
       time.sleep(3)
       
       # Execute startup script
       subprocess.run([
           'lxc', 'exec', container_name, '--',
           'bash', '/root/start.sh'
       ], check=True)
       
       return jsonify({
           'success': True,
           'container_name': container_name,
           'ip_address': static_ip,
           'message': f'Lab {template_name} started with static IP {static_ip}'
       })
       
   except subprocess.CalledProcessError as e:
       return jsonify({'success': False, 'error': e.stderr}), 500

@app.route('/stop-lab/<container_name>', methods=['DELETE'])
def stop_lab(container_name):
    """Stop and delete an LXD lab container"""
    try:
        # Stop the container
        subprocess.run([
            'lxc', 'stop', container_name
        ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, 
           universal_newlines=True, check=True)
        
        # Delete the container
        subprocess.run([
            'lxc', 'delete', container_name
        ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, 
           universal_newlines=True, check=True)
        
        return jsonify({
            'success': True,
            'message': f'Lab {container_name} stopped and deleted successfully'
        })
        
    except subprocess.CalledProcessError as e:
        return jsonify({
            'success': False,
            'error': e.stderr
        }), 500
    
if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000)