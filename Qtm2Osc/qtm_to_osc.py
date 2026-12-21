import asyncio
import qtm_rt
from qtm_rt.packet import QRTComponentType
from pythonosc import udp_client
import xml.etree.ElementTree as ET

# -------------------------------
# Settings
# -------------------------------
SKELETON_NAME = "MAR"
ROOT_NAME = "Hips"
JOINT_NAMES = ["Hips", "Spine", "Spine1", "Spine2", "Neck", "Head",
               "LeftShoulder", "LeftArm", "LeftForeArm", "LeftForeArmRoll", "LeftHand",
               "RightShoulder", "RightArm", "RightForeArm", "RightForeArmRoll", "RightHand",
               "LeftUpLeg", "LeftLeg", "LeftFoot", "LeftToeBase",
               "RightUpLeg", "RightLeg", "RightFoot", "RightToeBase"]

# filled in setup()
joint_ids = []
root_id = None
skeleton_index = 0

OSC_MARKER_POS = "/mocap/marker/pos"
OSC_JOINT_POS = "/mocap/joint/pos_world"
OSC_JOINT_ROT = "/mocap/joint/rot_world"

#OSC_ADDRESS_1 = "141.79.93.104" # AMLO Version
OSC_ADDRESS_1 = "127.0.0.1" # local test Version
OSC_PORT_1 = 9004
OSC_ADDRESS_2 = "127.0.0.1"
OSC_PORT_2 = 23456

JOINT_POS_SCALE = 1.0 / 10.0
MARKER_POS_SCALE = 1.0 / 100.0
DEBUG = False

osc_sender_1 = udp_client.SimpleUDPClient(OSC_ADDRESS_1, OSC_PORT_1)
osc_sender_2 = udp_client.SimpleUDPClient(OSC_ADDRESS_2, OSC_PORT_2)

def send_osc(address, data):
    osc_sender_1.send_message(address, data)
    osc_sender_2.send_message(address, data)

def to_xyz(p):
    return p if isinstance(p, tuple) else (p.x, p.y, p.z)

# -------------------------------
# QTM packet callback
# -------------------------------
def on_packet(packet):
    # --- markers ---
    if QRTComponentType.Component3d in packet.components:
        header, markers = packet.get_3d_markers()
        if markers:
            marker_positions = []
            for m in markers:
                x, y, z = to_xyz(m)
                marker_positions.extend([x * MARKER_POS_SCALE, y * MARKER_POS_SCALE, z * MARKER_POS_SCALE])
            send_osc(OSC_MARKER_POS, marker_positions)

    # --- skeleton ---
    if QRTComponentType.ComponentSkeleton in packet.components:
        header, skeletons = packet.get_skeletons()

        if skeleton_index >= len(skeletons) or not skeletons[skeleton_index]:
            return

        joints_by_id = {jid: (pos, rot) for jid, pos, rot in skeletons[skeleton_index]}
        if root_id not in joints_by_id:
            return
        hip_x, hip_y, hip_z = to_xyz(joints_by_id[root_id][0])

        joint_positions = []
        joint_rotations = []

        for jid in joint_ids:
            if jid not in joints_by_id:
                continue
            pos_raw, rot = joints_by_id[jid]

            x, y, z = to_xyz(pos_raw)
            x, y, z = x - hip_x, y - hip_y, z - hip_z

            # left-handed conversion
            #x, y, z = x, z, y

            if DEBUG:
                print(f"Joint ID {jid} | pos idx {len(joint_positions)} | rot idx {len(joint_rotations)}")

            joint_positions.extend([x * JOINT_POS_SCALE, y * JOINT_POS_SCALE, z * JOINT_POS_SCALE])
            joint_rotations.extend([rot.x, rot.y, rot.z, rot.w])

        send_osc(OSC_JOINT_POS, joint_positions)
        send_osc(OSC_JOINT_ROT, joint_rotations)

# -------------------------------
# Analyze Skeleton XML
# -------------------------------
def print_skeleton_info(xml_data):
    if isinstance(xml_data, str):
        xml_data = xml_data.encode("utf-8")
    root = ET.fromstring(xml_data)
    skeletons = list(root.iter("Skeleton"))
    print(f"Found {len(skeletons)} skeleton(s)")
    for sk in skeletons:
        segs = list(sk.iter("Segment"))
        print(f"\nSkeleton '{sk.get('Name')}' ({len(segs)} joints):")
        for seg in segs:
            print(f"  ID {int(seg.get('ID')):3d}  {seg.get('Name')}")

def get_skeleton_index(xml_data, skeleton_name):
    if isinstance(xml_data, str):
        xml_data = xml_data.encode("utf-8")
    root = ET.fromstring(xml_data)
    names = [s.get("Name") for s in root.iter("Skeleton")]
    if skeleton_name not in names:
        raise ValueError(f"Skeleton '{skeleton_name}' not found. Available: {names}")
    return names.index(skeleton_name)

def get_joint_ids(xml_data, skeleton_name, joint_names):
    if isinstance(xml_data, str):
        xml_data = xml_data.encode("utf-8")
    root = ET.fromstring(xml_data)
    skeleton = next((s for s in root.iter("Skeleton") if s.get("Name") == skeleton_name), None)
    if skeleton is None:
        available = [s.get("Name") for s in root.iter("Skeleton")]
        raise ValueError(f"Skeleton '{skeleton_name}' not found. Available: {available}")

    name_to_id = {seg.get("Name"): int(seg.get("ID")) for seg in skeleton.iter("Segment")}

    missing = [n for n in joint_names if n not in name_to_id]
    if missing:
        print(f"Warning: joints not found in '{skeleton_name}': {missing}")

    return [name_to_id[n] for n in joint_names if n in name_to_id]

# -------------------------------
# Async setup
# -------------------------------
async def setup():
    global joint_ids, root_id, skeleton_index
    try:
        connection = await qtm_rt.connect("127.0.0.1")
        if connection is None:
            print("Could not connect to QTM")
            return

        xml_data = await connection.get_parameters(parameters=["skeleton"])

        if DEBUG:
            print_skeleton_info(xml_data)

        skeleton_index = get_skeleton_index(xml_data, SKELETON_NAME)
        joint_ids = get_joint_ids(xml_data, SKELETON_NAME, JOINT_NAMES)
        root_ids = get_joint_ids(xml_data, SKELETON_NAME, [ROOT_NAME])
        if not root_ids:
            raise ValueError(f"Root joint '{ROOT_NAME}' not found in '{SKELETON_NAME}'")
        root_id = root_ids[0]

        print("Skeleton index:", skeleton_index)
        print("Root ID:", root_id)
        print("Forwarding joint IDs:", joint_ids)

        await connection.stream_frames(
            components=["skeleton:global", "3d"],
            frames=["frequency:50"],
            on_packet=on_packet,
        )
    except Exception:
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    asyncio.ensure_future(setup())
    asyncio.get_event_loop().run_forever()