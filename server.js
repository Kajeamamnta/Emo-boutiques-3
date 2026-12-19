const crypto = require('node:crypto');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const bcrypt = require('bcryptjs');
const cors = require('cors');
const express = require('express');
const jwt = require('jsonwebtoken');
const multer = require('multer');
const { Server } = require('socket.io');

const app = express();
const server = http.createServer(app);
const PORT = Number(process.env.PORT) || 3000;
const JWT_SECRET = process.env.JWT_SECRET || (process.env.NODE_ENV === 'production' ? '' : crypto.randomBytes(32).toString('hex'));
const APP_ORIGIN = process.env.APP_ORIGIN || `http://localhost:${PORT}`;
const DATA_DIR = process.env.DATA_DIR || path.join(__dirname, 'data');
const UPLOAD_DIR = process.env.UPLOAD_DIR || path.join(__dirname, 'uploads');
const DB_FILE = path.join(DATA_DIR, 'database.json');

if (!JWT_SECRET || (process.env.NODE_ENV === 'production' && !process.env.JWT_SECRET)) {
  throw new Error('JWT_SECRET must be set to a strong secret in production.');
}

for (const dir of [DATA_DIR, UPLOAD_DIR]) fs.mkdirSync(dir, { recursive: true });

const io = new Server(server, { cors: { origin: APP_ORIGIN } });
app.use(cors({ origin: APP_ORIGIN }));
app.use(express.json({ limit: '100kb' }));
app.use('/uploads', express.static(UPLOAD_DIR));
app.use(express.static(path.join(__dirname, 'public')));

const emptyDB = () => ({ users: [], posts: [], messages: [], media: [] });
let db = emptyDB();

if (fs.existsSync(DB_FILE)) {
  db = { ...emptyDB(), ...JSON.parse(fs.readFileSync(DB_FILE, 'utf8')) };
} else {
  const { ADMIN_EMAIL, ADMIN_PASSWORD, ADMIN_NAME = 'Administrateur Ba Bembe' } = process.env;
  if (ADMIN_EMAIL && ADMIN_PASSWORD) {
    const [firstName, ...lastParts] = ADMIN_NAME.trim().split(/\s+/);
    db.users.push({
      id: crypto.randomUUID(),
      firstName,
      lastName: lastParts.join(' ') || 'Admin',
      email: ADMIN_EMAIL.trim().toLowerCase(),
      password: bcrypt.hashSync(ADMIN_PASSWORD, 12),
      role: 'admin',
      isActive: true,
      createdAt: new Date().toISOString()
    });
  }
  saveDB();
}

function saveDB() {
  const temporaryFile = `${DB_FILE}.tmp`;
  fs.writeFileSync(temporaryFile, JSON.stringify(db, null, 2), { mode: 0o600 });
  fs.renameSync(temporaryFile, DB_FILE);
}

function publicUser(user) {
  const { password, ...safeUser } = user;
  return safeUser;
}

function createToken(user) {
  return jwt.sign({ id: user.id }, JWT_SECRET, { expiresIn: '7d' });
}

function authenticate(req, res, next) {
  const token = req.headers.authorization?.match(/^Bearer (.+)$/i)?.[1];
  if (!token) return res.status(401).json({ success: false, message: 'Non authentifié' });
  try {
    const { id } = jwt.verify(token, JWT_SECRET);
    const user = db.users.find((entry) => entry.id === id && entry.isActive);
    if (!user) return res.status(401).json({ success: false, message: 'Utilisateur non trouvé' });
    req.user = user;
    return next();
  } catch {
    return res.status(401).json({ success: false, message: 'Token invalide' });
  }
}

function requireAdmin(req, res, next) {
  if (req.user?.role !== 'admin') return res.status(403).json({ success: false, message: 'Accès admin requis' });
  return next();
}

app.get('/api/health', (_req, res) => res.json({ status: 'ok', users: db.users.length, posts: db.posts.length }));

app.post('/api/auth/register', (req, res) => {
  const { firstName, lastName, email, password, phone, village, clan, location } = req.body;
  if (![firstName, lastName, email, password].every((value) => typeof value === 'string' && value.trim())) {
    return res.status(400).json({ success: false, message: 'Champs requis manquants' });
  }
  if (password.length < 8) return res.status(400).json({ success: false, message: 'Le mot de passe doit contenir au moins 8 caractères' });
  const normalizedEmail = email.trim().toLowerCase();
  if (db.users.some((user) => user.email === normalizedEmail)) {
    return res.status(409).json({ success: false, message: 'Email déjà utilisé' });
  }
  const user = {
    id: crypto.randomUUID(),
    firstName: firstName.trim(),
    lastName: lastName.trim(),
    email: normalizedEmail,
    password: bcrypt.hashSync(password, 12),
    phone: typeof phone === 'string' ? phone.trim() : '',
    village: typeof village === 'string' ? village.trim() : '',
    clan: typeof clan === 'string' ? clan.trim() : '',
    location: typeof location === 'string' ? location.trim() : '',
    role: 'member',
    isActive: true,
    createdAt: new Date().toISOString()
  };
  db.users.push(user);
  saveDB();
  return res.status(201).json({ success: true, token: createToken(user), user: publicUser(user) });
});

app.post('/api/auth/login', (req, res) => {
  const email = typeof req.body.email === 'string' ? req.body.email.trim().toLowerCase() : '';
  const password = typeof req.body.password === 'string' ? req.body.password : '';
  const user = db.users.find((entry) => entry.email === email);
  if (!user || !bcrypt.compareSync(password, user.password)) {
    return res.status(401).json({ success: false, message: 'Email ou mot de passe incorrect' });
  }
  if (!user.isActive) return res.status(403).json({ success: false, message: 'Compte désactivé' });
  return res.json({ success: true, token: createToken(user), user: publicUser(user) });
});

app.get('/api/auth/me', authenticate, (req, res) => res.json({ success: true, user: publicUser(req.user) }));
app.get('/api/users', authenticate, (req, res) => {
  const users = db.users.map((user) => {
    const safeUser = publicUser(user);
    if (req.user.role !== 'admin' && user.id !== req.user.id) {
      delete safeUser.email;
      delete safeUser.phone;
    }
    return safeUser;
  });
  res.json({ success: true, users });
});

app.get('/api/posts', (_req, res) => res.json({
  success: true,
  posts: [...db.posts].sort((a, b) => new Date(b.createdAt) - new Date(a.createdAt))
}));
app.post('/api/posts', authenticate, requireAdmin, (req, res) => {
  const { title, content, category = 'communauté' } = req.body;
  if (![title, content].every((value) => typeof value === 'string' && value.trim())) {
    return res.status(400).json({ success: false, message: 'Titre et contenu requis' });
  }
  const post = {
    id: crypto.randomUUID(),
    title: title.trim(),
    content: content.trim(),
    category: String(category).slice(0, 60),
    author: `${req.user.firstName} ${req.user.lastName}`,
    createdAt: new Date().toISOString()
  };
  db.posts.push(post);
  saveDB();
  return res.status(201).json({ success: true, post });
});
app.delete('/api/posts/:id', authenticate, requireAdmin, (req, res) => {
  const before = db.posts.length;
  db.posts = db.posts.filter((post) => post.id !== req.params.id);
  if (before === db.posts.length) return res.status(404).json({ success: false, message: 'Publication non trouvée' });
  saveDB();
  return res.json({ success: true });
});

const storage = multer.diskStorage({
  destination: (_req, _file, callback) => callback(null, UPLOAD_DIR),
  filename: (_req, file, callback) => {
    const extension = { 'image/jpeg': '.jpg', 'image/png': '.png', 'image/gif': '.gif', 'image/webp': '.webp', 'video/mp4': '.mp4', 'application/pdf': '.pdf' }[file.mimetype];
    callback(null, `${crypto.randomUUID()}${extension}`);
  }
});
const upload = multer({
  storage,
  limits: { fileSize: 15 * 1024 * 1024 },
  fileFilter: (_req, file, callback) => {
    const allowed = /^(image\/(jpeg|png|gif|webp)|video\/mp4|application\/pdf)$/;
    callback(allowed.test(file.mimetype) ? null : new Error('Type de fichier non autorisé'), allowed.test(file.mimetype));
  }
});
app.post('/api/media/upload', authenticate, upload.single('file'), (req, res) => {
  if (!req.file) return res.status(400).json({ success: false, message: 'Aucun fichier' });
  const media = {
    id: crypto.randomUUID(),
    filename: req.file.filename,
    url: `/uploads/${encodeURIComponent(req.file.filename)}`,
    type: req.file.mimetype,
    size: req.file.size,
    uploadedBy: req.user.id,
    createdAt: new Date().toISOString()
  };
  db.media.push(media);
  saveDB();
  return res.status(201).json({ success: true, media });
});
app.use((error, _req, res, _next) => {
  if (error instanceof multer.MulterError || error.message === 'Type de fichier non autorisé') {
    return res.status(400).json({ success: false, message: error.message });
  }
  console.error(error);
  return res.status(500).json({ success: false, message: 'Erreur serveur' });
});

io.use((socket, next) => {
  try {
    const token = socket.handshake.auth?.token;
    const { id } = jwt.verify(token, JWT_SECRET);
    const user = db.users.find((entry) => entry.id === id && entry.isActive);
    if (!user) return next(new Error('Non authentifié'));
    socket.data.user = user;
    return next();
  } catch {
    return next(new Error('Non authentifié'));
  }
});
io.on('connection', (socket) => {
  socket.on('send-message', (text) => {
    if (typeof text !== 'string' || !text.trim() || text.length > 2000) return;
    const message = {
      id: crypto.randomUUID(),
      text: text.trim(),
      user: `${socket.data.user.firstName} ${socket.data.user.lastName}`,
      timestamp: new Date().toISOString()
    };
    db.messages.push(message);
    db.messages = db.messages.slice(-1000);
    saveDB();
    io.emit('new-message', message);
  });
});

app.get('*', (req, res, next) => {
  if (req.path.startsWith('/api/') || req.path.startsWith('/uploads/')) return next();
  return res.sendFile(path.join(__dirname, 'public', 'index.html'));
});

server.listen(PORT, () => console.log(`Le Ba Bembe écoute sur le port ${PORT}`));
