// PHONE-UPLOAD: the "upload" wording: sending a picture or clip from this phone to the PC, and why one is refused
// (by the code the page, the gateway or the PC gives). Strict JSON between the markers (see labels.js).

export const upload =
  /* labels:begin */
  {
    "title": "Send a file to the PC",
    "summary": "A picture or a clip from this phone, to make clips with.",
    "none": "The PC does not take files from this phone yet.",
    "intro": "This queues nothing on the PC. Keep the app open until the file is sent.",
    "purpose": {"start_picture": "Start picture", "drag_video": "Drag clip", "mask_video": "Drag mask clip"},
    "about": {
      "start_picture": "A picture to make a clip from. Its location data stays on the phone.",
      "drag_video": "Shows the movement a clip follows.",
      "mask_video": "Marks what moves, white on black."
    },
    "limit_picture": "At least {min} pixels on each side.",
    "limit_video": "MP4 or MOV, up to {mb} MB and {seconds} seconds.",
    "spot": {"start_picture": "Send a picture from this phone", "drag_video": "Send a clip from this phone", "mask_video": "Send a clip from this phone"},
    "choose": {"start_picture": "Choose a picture", "drag_video": "Choose a clip", "mask_video": "Choose a clip"},
    "progress": "Sent so far",
    "cancel": "Cancel",
    "retry": "Try again",
    "use": "Use it",
    "stage": {
      "reading": "Reading the file…",
      "sending": "{percent}% sent",
      "offline": "No connection. {percent}% is sent; it goes on by itself when the connection is back.",
      "unfinished": "The last file was not fully sent. Choose the same file to go on where it stopped.",
      "waiting": "Sent. The PC fetches and checks it when it is on. You can leave this page.",
      "arriving": "The PC has it. Waiting for it to show up in the lists…",
      "ready": "It is on the PC and ready to use.",
      "cancelled": "Cancelled."
    },
    "refused": {
      "other": "The file was not taken. Try again.",
      "wrong_type": "This is not a file type the PC takes, or its content does not match its type.",
      "not_allowed": "This is not a file type the PC takes.",
      "unreadable": "The file could not be read. It may be damaged.",
      "too_large": "The file is too large.",
      "too_many_bytes": "The file is too large.",
      "picture_size": "The picture is too small or too large.",
      "video_size": "The clip's picture size is not one the PC takes.",
      "video_unsupported": "The PC cannot read this kind of clip.",
      "video_hdr": "This is an HDR clip, and its colours would be washed out. Send one recorded without HDR.",
      "not_one_video_stream": "The file must hold exactly one clip.",
      "video_too_many_frames": "The clip has too many frames. Send a shorter one.",
      "video_too_short": "The clip is too short.",
      "video_too_long": "The clip is too long.",
      "video_too_fast": "The clip has too many frames a second.",
      "result_too_large": "The file became too large when the PC cleaned it. Send a shorter or smaller one.",
      "time_limit": "The PC took too long to check the file. Send a shorter or smaller one.",
      "memory_limit": "The file needs too much memory on the PC. Send a smaller one.",
      "check_unavailable": "The PC cannot check files right now. Try again later.",
      "write_failed": "The PC could not save the file. Check its disk space and Motion Library.",
      "hash_mismatch": "The file changed on the way. Send it again.",
      "file_gone": "The file was gone before the PC fetched it. Send it again.",
      "not_open": "This upload was closed. Send the file again.",
      "request_expired": "The PC was away too long, so the file expired. Send it again.",
      "pc_unsupported": "The PC does not take this kind of file now.",
      "too_many_uploads": "Too many files are on their way to the PC. Wait until it has fetched one, or cancel one in the Queue.",
      "daily_limit": "This phone has sent as much as it may in one day. Try again tomorrow.",
      "uploads_full": "There is no room for more files until the PC has fetched some.",
      "storage_unavailable": "There is no disk space for this file on the way to the PC. Try again later.",
      "not_enrolled": "This phone is not paired any more.",
      "pairing_expired": "This phone was not used for 60 days. Pair it again from the PC.",
      "not_granted": "This phone may not queue work on the PC.",
      "device_revoked": "This phone is not paired any more."
    }
  }
  /* labels:end */
;
