#!/usr/bin/env python3
"""Video and audio formats shown while a disc rips: from MakeMKV's disc info, and exactly from the ripped file
(ffprobe output). Run: python3 tests/test_formats.py"""
import os, sys, tempfile

tmp = tempfile.mkdtemp(prefix='rs-fmt-')
os.environ.update(RS_DATA=tmp, RS_MOVIES=tmp, RS_TV=tmp, RS_HOME=tmp)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ripstation as rs  # noqa: E402

rs.add_event = lambda *a, **k: None
bad = 0


def check(label, got, want):
    global bad
    ok = got == want
    bad += not ok
    print('%s %s -> %r%s' % ('ok  ' if ok else 'FAIL', label, got, '' if ok else ', want %r' % (want,)))


# MakeMKV robot output for a 4K disc (one title, video + 3 audio + 2 subtitle streams)
info = '''CINFO:2,0,"Interstellar"
TINFO:0,9,0,"2:49:03"
TINFO:0,11,0,"80400000000"
SINFO:0,0,1,6201,"Video"
SINFO:0,0,5,0,"V_MPEGH/ISO/HEVC"
SINFO:0,0,6,0,"MpegH"
SINFO:0,0,7,0,"MpegH HEVC Main10@L5.1"
SINFO:0,0,19,0,"3840x2160"
SINFO:0,0,21,0,"23.976 (24000/1001)"
SINFO:0,1,1,6202,"Audio"
SINFO:0,1,3,0,"eng"
SINFO:0,1,4,0,"English"
SINFO:0,1,5,0,"A_TRUEHD"
SINFO:0,1,6,0,"TrueHD"
SINFO:0,1,7,0,"Dolby TrueHD Atmos"
SINFO:0,1,14,0,"8"
SINFO:0,1,40,0,"7.1"
SINFO:0,2,1,6202,"Audio"
SINFO:0,2,3,0,"fra"
SINFO:0,2,4,0,"French"
SINFO:0,2,5,0,"A_AC3"
SINFO:0,2,6,0,"DD"
SINFO:0,2,7,0,"Dolby Digital"
SINFO:0,2,14,0,"6"
SINFO:0,3,1,6202,"Audio"
SINFO:0,3,3,0,"spa"
SINFO:0,3,4,0,"Spanish"
SINFO:0,3,5,0,"A_DTS"
SINFO:0,3,6,0,"DTS-HD MA"
SINFO:0,3,7,0,"DTS-HD MA"
SINFO:0,3,14,0,"6"
SINFO:0,3,40,0,"5.1"
SINFO:0,4,1,6203,"Subtitles"
SINFO:0,5,1,6203,"Subtitles"'''.splitlines()
disc = rs.parse_info(info)
t = disc['titles'][0]
check('title still parsed', (t['id'], round(t['dur']), t['bytes']), (0, 10143, 80400000000.0))
check('streams kept in order', len(t['streams']), 6)
f = rs.disc_formats(t['streams'])
check('video from disc (4K HEVC 10-bit disc counts as HDR10)', f['video'], ['4K', 'HEVC 10-bit', 'HDR10', '23.976 fps'])
check('audio from disc', f['audio'], ['Dolby TrueHD Atmos 7.1 · English', 'Dolby Digital 5.1 · French', 'DTS-HD MA 5.1 · Spanish'])
check('subtitles counted', f['subs'], 2)
check('marked as disc info', f['from'], 'disc')
check('no streams', rs.disc_formats([]), {'video': [], 'audio': [], 'subs': 0, 'from': 'disc'})

# ffprobe on the ripped file: Dolby Vision profile 7 + HDR10, TrueHD Atmos
probe = [
    {'codec_type': 'video', 'codec_name': 'hevc', 'width': 3840, 'height': 2160, 'pix_fmt': 'yuv420p10le',
     'color_transfer': 'smpte2084', 'r_frame_rate': '24000/1001',
     'side_data_list': [{'side_data_type': 'DOVI configuration record', 'dv_profile': 7, 'dv_level': 6}]},
    {'codec_type': 'audio', 'codec_name': 'truehd', 'profile': 'Dolby TrueHD + Dolby Atmos', 'channels': 8, 'tags': {'language': 'eng'}},
    {'codec_type': 'audio', 'codec_name': 'dts', 'profile': 'DTS-HD MA + DTS:X', 'channels': 8, 'tags': {'language': 'eng'}},
    {'codec_type': 'audio', 'codec_name': 'ac3', 'channels': 2, 'tags': {'language': 'eng', 'title': 'Commentary'}},
    {'codec_type': 'subtitle', 'codec_name': 'hdmv_pgs_subtitle'},
]
f = rs.formats_from_probe(probe)
check('video from file', f['video'], ['4K', 'HEVC 10-bit', 'Dolby Vision profile 7 + HDR10', '23.976 fps'])
check('audio from file', f['audio'], ['Dolby TrueHD Atmos 7.1 · English', 'DTS:X 7.1 · English', 'Dolby Digital stereo · English (commentary)'])
check('marked as file info', f['from'], 'file')
f = rs.formats_from_probe([{'codec_type': 'video', 'codec_name': 'h264', 'width': 1920, 'height': 1080, 'pix_fmt': 'yuv420p',
                            'color_transfer': 'bt709', 'r_frame_rate': '24000/1001'},
                           {'codec_type': 'audio', 'codec_name': 'dts', 'profile': 'DTS-HD MA', 'channels': 6, 'tags': {'language': 'und'}}])
check('Blu-ray SDR', f['video'], ['1080p', 'H.264', 'SDR', '23.976 fps'])
check('unknown language left out', f['audio'], ['DTS-HD MA 5.1'])
check('nothing readable', rs.formats_from_probe([]), None)
check('summary line', rs.formats_line({'video': ['4K', 'HEVC'], 'audio': ['A', 'B', 'C']}), 'Video: 4K, HEVC | Audio: A (+2 more)')

# 21.5.2: MakeMKV's '5.1(side)' layout, and a half-read growing file must not replace the disc info
f = rs.disc_formats([{1: 'Video', 7: 'MpegH HEVC Main10@L5.1', 19: '3840x2160', 21: '23.976 (24000/1001)'},
                     {1: 'Audio', 4: 'French', 5: 'A_AC3', 7: 'Dolby Digital', 14: '6', 40: '5.1(side)'}])
check('side layout cleaned', f['audio'], ['Dolby Digital 5.1 · French'])
disc_f = {'video': ['4K'], 'audio': ['a', 'b', 'c']}
check('partial probe (no video) refused', rs.probe_ok({'video': [], 'audio': ['Dolby Digital Plus 5.1']}, disc_f), False)
check('partial probe (missing tracks) refused', rs.probe_ok({'video': ['4K'], 'audio': ['a']}, disc_f), False)
check('full probe accepted', rs.probe_ok({'video': ['4K'], 'audio': ['a', 'b', 'c']}, disc_f), True)
check('nothing from ffprobe refused', rs.probe_ok(None, disc_f), False)

# 23.3.0: a 1080p Blu-ray is not HDR; a second 1080p HEVC layer on a 4K disc is the Dolby Vision enhancement layer
f = rs.disc_formats([{1: 'Video', 5: 'V_MPEG4/ISO/AVC', 7: 'Mpeg4 AVC High@L4.1', 19: '1920x1080', 21: '23.976 (24000/1001)'}])
check('Blu-ray not marked HDR', f['video'], ['1080p', 'H.264', '23.976 fps'])
uhd = {1: 'Video', 5: 'V_MPEGH/ISO/HEVC', 6: 'MpegH', 7: 'MpegH HEVC Main10@L5.1', 19: '3840x2160', 21: '23.976 (24000/1001)'}
f = rs.disc_formats([uhd, {1: 'Video', 5: 'V_MPEGH/ISO/HEVC', 6: 'MpegH', 7: 'MpegH HEVC Main10@L5.1', 19: '1920x1080'}])
check('Dolby Vision layer spotted on the disc', f['video'], ['4K', 'HEVC 10-bit', 'Dolby Vision + HDR10', '23.976 fps'])
f = rs.disc_formats([{**uhd, 30: 'MpegH HEVC Main10@L5.1 Dolby Vision'}])
check('Dolby Vision named by MakeMKV', f['video'], ['4K', 'HEVC 10-bit', 'Dolby Vision + HDR10', '23.976 fps'])

# 24.26.1: Dune names Dolby Vision only by its codec tag, so the page showed plain HDR10 for the whole rip
dune = 'MpegH HEVC Main10@L5.1 (dvhe.07.06 BL+MEL+RPU)'
f = rs.disc_formats([{**uhd, 7: dune, 22: '65536', 30: dune}])
check("Dolby Vision from MakeMKV's codec tag (Dune)", f['video'], ['4K', 'HEVC 10-bit', 'Dolby Vision profile 7 + HDR10', '23.976 fps'])

# HDR10+ rides on the frames, not the header
check('HDR10+ frame data spotted', rs.frames_have_hdr10plus('{"frames":[{"side_data_list":[{"side_data_type":"HDR Dynamic Metadata SMPTE2094-40 (HDR10+)"}]}]}'), True)
check('plain HDR10 frames', rs.frames_have_hdr10plus('{"frames":[{"side_data_list":[{"side_data_type":"Mastering display metadata"}]}]}'), False)
check('HDR10 becomes HDR10+', rs.mark_hdr10plus({'video': ['4K', 'HEVC 10-bit', 'Dolby Vision profile 7 + HDR10', '23.976 fps']})['video'][2], 'Dolby Vision profile 7 + HDR10+')

print('\nall passed' if not bad else '\n%d FAILED' % bad)
sys.exit(1 if bad else 0)
