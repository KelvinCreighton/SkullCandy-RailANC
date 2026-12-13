Put Android Bluetooth captures (btsnoop_hci.log) here while investigating.
They are git-ignored on purpose: captures include your devices' addresses and other
Bluetooth traffic. Decode one with: ./railanc.py decode captures/btsnoop_hci.log
