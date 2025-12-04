import json
import subprocess
import uuid
import os
import glob
from fastapi import FastAPI, HTTPException, BackgroundTasks, Form, Request
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
app = FastAPI()
# Enable CORS for all origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], 
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
class VideoRequest(BaseModel):
    url: str
    cookies: str = None
def cleanup_files(file_paths: list):
    """Function to delete temp files after download is complete"""
    for path in file_paths:
        if path and os.path.exists(path):
            try:
                os.remove(path)
                print(f"Deleted temp file: {path}")
            except Exception as e:
                print(f"Error deleting {path}: {e}")
@app.on_event("startup")
async def startup_event():
    try:
        import multipart
    except ImportError:
        print("\n❌ CRITICAL ERROR: 'python-multipart' is missing!")
        print("   Please run: pip install python-multipart\n")
@app.get("/")
def read_root():
    """Serve the index.html file directly when accessing http://127.0.0.1:8000"""
    if os.path.exists("index.html"):
        return FileResponse("index.html")
    return {"message": "Backend Running. index.html not found.", "status": "ok"}
@app.post("/api/analyze")
def analyze_video(req: VideoRequest):
    print(f"Analyzing URL: {req.url}")
    cookie_file = None
    try:
        cmd = ["yt-dlp", "-J", "--flat-playlist", req.url]
        
        # Handle Cookies
        if req.cookies and len(req.cookies.strip()) > 0:
            cookie_file = f"temp_cookies_analyze_{uuid.uuid4()}.txt"
            with open(cookie_file, "w", encoding="utf-8") as f:
                f.write(req.cookies)
            cmd.extend(["--cookies", cookie_file])
        # Run yt-dlp
        result = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8')
        
        # Cleanup cookie file immediately
        if cookie_file and os.path.exists(cookie_file):
            os.remove(cookie_file)
        if result.returncode != 0:
            print(f"Error: {result.stderr}")
            raise HTTPException(status_code=400, detail=f"yt-dlp error: {result.stderr}")
        video_data = json.loads(result.stdout)
        
        # Extract relevant data
        title = video_data.get("title", "Unknown Title")
        thumbnail = video_data.get("thumbnail", "")
        extractor = video_data.get("extractor_key", "Unknown Platform")
        description = video_data.get("description", "")
        formats = []
        raw_formats = video_data.get("formats", [])
        
        for f in raw_formats:
            ext = f.get("ext")
            if ext not in ["mp4", "m4a", "webm", "mp3"]:
                continue
                
            resolution = f.get("resolution")
            note = f.get("format_note", "")
            filesize = f.get("filesize") or f.get("filesize_approx") or 0
            
            if filesize:
                size_mb = filesize / (1024*1024)
                filesize_str = f"{size_mb:.1f}MB"
            else:
                filesize_str = "Unknown"
            
            is_audio = f.get("vcodec") == "none" or ext == "mp3" or ext == "m4a"
            
            # Create a clean resolution string
            res_str = "Audio Only" if is_audio else (resolution or note or "Unknown")
            fmt_entry = {
                "format_id": f["format_id"],
                "ext": ext,
                "resolution": res_str,
                "filesize": filesize_str,
                "is_audio": is_audio
            }
            formats.append(fmt_entry)
        # Filter and take top results to avoid UI clutter
        final_formats = formats[::-1][:15] 
        return {
            "title": title,
            "thumbnail": thumbnail,
            "platform": extractor,
            "description": description,
            "formats": final_formats
        }
    except Exception as e:
        print(f"Exception in analyze: {str(e)}")
        if cookie_file and os.path.exists(cookie_file):
            try: os.remove(cookie_file)
            except: pass
        raise HTTPException(status_code=500, detail=str(e))
@app.post("/api/download")
def download_video(
    background_tasks: BackgroundTasks,
    url: str = Form(...), 
    format_id: str = Form(...),
    cookies: str = Form(None)
):
    """
    1. Downloads video to server (using yt-dlp).
    2. Returns it as a file stream to the browser.
    3. Deletes the file from server after sending.
    """
    print(f"⬇️  Download Requested: {url} (Format: {format_id})")
    
    request_id = str(uuid.uuid4())
    # Output template ensures we know the filename
    output_template = f"download_{request_id}.%(ext)s"
    
    cookie_file = None
    downloaded_file = None
    try:
        # Force merge into mp4 if possible for compatibility
        cmd = [
            "yt-dlp", 
            "-f", format_id, 
            "-o", output_template,
            "--force-overwrites",
            "--merge-output-format", "mp4",
            url
        ]
        if cookies and len(cookies.strip()) > 0:
            cookie_file = f"temp_cookies_dl_{request_id}.txt"
            with open(cookie_file, "w", encoding="utf-8") as f:
                f.write(cookies)
            cmd.extend(["--cookies", cookie_file])
        
        print(f"Running yt-dlp...")
        subprocess.run(cmd, check=True)
        
        # Find the downloaded file (extension might vary)
        search_pattern = f"download_{request_id}.*"
        files_found = glob.glob(search_pattern)
        
        if not files_found:
            raise Exception("File downloaded but not found on disk.")
            
        downloaded_file = files_found[0]
        filename = os.path.basename(downloaded_file)
        print(f"✅ File ready: {filename}")
        # Schedule cleanup
        files_to_clean = [downloaded_file]
        if cookie_file:
            files_to_clean.append(cookie_file)
            
        background_tasks.add_task(cleanup_files, files_to_clean)
        # Return the file as an attachment (triggers browser download)
        return FileResponse(
            path=downloaded_file, 
            filename=filename,
            media_type='application/octet-stream',
            headers={"Content-Disposition": f"attachment; filename={filename}"}
        )
    except subprocess.CalledProcessError as e:
        print(f"❌ Download failed: {e}")
        cleanup_files([cookie_file])
        raise HTTPException(status_code=500, detail="Server failed to download video from source.")
    except Exception as e:
        print(f"❌ General Error: {str(e)}")
        cleanup_files([cookie_file])
        if downloaded_file:
            cleanup_files([downloaded_file])
        raise HTTPException(status_code=500, detail=str(e))
if __name__ == "__main__":
    import uvicorn
    print("🚀 Server starting on http://127.0.0.1:8000")
    uvicorn.run(app, host="0.0.0.0", port=8000)