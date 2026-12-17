//! `skywire.FrameRing`, the writer side: a file-backed mmap per stream, 3 slots of (16 byte header holding the frame id, pixels). Same file
//! header (`LEVSKY1\0`, slots, header size, capacity; 64 bytes), same generations: a frame too big for the slots makes a new, larger file and the
//! old one is unlinked (a client that has it mapped reads it to the end). The id is zero while the pixels are being written.
use anyhow::Result;
use memmap2::MmapMut;
use std::{fs::{File, OpenOptions}, path::PathBuf, sync::atomic::{fence, Ordering}};

pub const SLOTS: usize = 3;
pub const HEADER: usize = 16;
pub const FILE_HEADER: usize = 64;

pub struct Slot { pub path: String, pub slot: usize, pub frame_id: u64, pub nbytes: usize }

pub struct Ring {
    name: String, folder: PathBuf, capacity: usize, generation: u64, path: Option<PathBuf>, file: Option<File>, map: Option<MmapMut>, next: usize, frame_id: u64,
}

impl Ring {
    pub fn new(name: &str, folder: PathBuf) -> Self { Self { name: name.into(), folder, capacity: 0, generation: 0, path: None, file: None, map: None, next: 0, frame_id: 0 } }

    fn open(&mut self, capacity: usize) -> Result<()> {
        self.close();
        self.generation += 1;
        self.capacity = capacity;
        let path = self.folder.join(format!("frames-{}-{}-{}.bin", std::process::id(), self.name, self.generation));
        let mut o = OpenOptions::new(); o.read(true).write(true).create(true).truncate(true);
        #[cfg(unix)] { use std::os::unix::fs::OpenOptionsExt; o.mode(0o600); }
        let file = o.open(&path)?;
        file.set_len((FILE_HEADER + SLOTS * (HEADER + capacity)) as u64)?;
        let mut map = unsafe { MmapMut::map_mut(&file)? };
        map[..8].copy_from_slice(b"LEVSKY1\0");
        map[8..12].copy_from_slice(&(SLOTS as u32).to_le_bytes());
        map[12..16].copy_from_slice(&(HEADER as u32).to_le_bytes());
        map[16..20].copy_from_slice(&(capacity as u32).to_le_bytes());
        self.path = Some(path); self.file = Some(file); self.map = Some(map);
        Ok(())
    }

    pub fn close(&mut self) {
        self.map = None; self.file = None;
        if let Some(p) = self.path.take() { let _ = std::fs::remove_file(p); }
    }

    /// Put one frame in the next slot.
    pub fn write(&mut self, pixels: &[u8]) -> Result<Slot> {
        let size = pixels.len();
        if self.map.is_none() || size > self.capacity { self.open((1usize << 20).max((size as f64 * 1.25) as usize))?; }
        let slot = self.next;
        self.next = (self.next + 1) % SLOTS;
        self.frame_id += 1;
        let off = FILE_HEADER + slot * (HEADER + self.capacity);
        let map = self.map.as_mut().unwrap();
        map[off..off + 8].copy_from_slice(&0u64.to_le_bytes());
        fence(Ordering::SeqCst);
        map[off + HEADER..off + HEADER + size].copy_from_slice(pixels);
        fence(Ordering::SeqCst);
        map[off..off + 8].copy_from_slice(&self.frame_id.to_le_bytes());
        Ok(Slot { path: self.path.as_ref().unwrap().to_string_lossy().into(), slot, frame_id: self.frame_id, nbytes: size })
    }
}

impl Drop for Ring { fn drop(&mut self) { self.close(); } }
