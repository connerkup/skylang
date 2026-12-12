// Language X 60 FPS Retro Arcade Game Engine
console.info("Language X SpaceDefender Game Engine Loaded");

/* @lx:owned GameCanvasRoot */
function lx_GameCanvasRoot() {
  const canvas = document.getElementById('gameCanvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');

  // Game Engine State (Language X Entity Mirror)
  const player = { x: canvas.width / 2, y: canvas.height - 60, width: 40, height: 40, health: 100, score: 0, speed: 6 };
  const bullets = [];
  const enemies = [];
  const particles = [];
  const stars = [];

  // Initialize Animated Starfield
  for (let i = 0; i < 80; i++) {
    stars.push({ x: Math.random() * canvas.width, y: Math.random() * canvas.height, size: Math.random() * 2 + 1, speed: Math.random() * 2 + 0.5 });
  }

  const keys = {};
  window.addEventListener('keydown', (e) => { keys[e.key] = true; if (e.key === ' ' || e.key === 'ArrowUp') e.preventDefault(); });
  window.addEventListener('keyup', (e) => { keys[e.key] = false; });

  let lastFireTime = 0;

  function spawnEnemy() {
    if (enemies.length < 8 && Math.random() < 0.03) {
      enemies.push({ x: Math.random() * (canvas.width - 40) + 20, y: -30, width: 32, height: 32, speed: Math.random() * 1.5 + 1.5, hp: 1 });
    }
  }

  function createExplosion(x, y, color) {
    for (let i = 0; i < 15; i++) {
      particles.push({
        x, y,
        vx: (Math.random() - 0.5) * 6,
        vy: (Math.random() - 0.5) * 6,
        life: 25,
        color: color || '#f43f5e'
      });
    }
  }

  function update() {
    if (player.health <= 0) return;

    // Player Movement Controls
    if ((keys['ArrowLeft'] || keys['a'] || keys['A']) && player.x > player.width / 2) player.x -= player.speed;
    if ((keys['ArrowRight'] || keys['d'] || keys['D']) && player.x < canvas.width - player.width / 2) player.x += player.speed;

    // Fire Laser Contract Invocation
    const now = Date.now();
    if ((keys[' '] || keys['ArrowUp'] || keys['w'] || keys['W']) && now - lastFireTime > 180) {
      bullets.push({ x: player.x, y: player.y - 20, speed: 10 });
      lastFireTime = now;
    }

    // Update Stars
    stars.forEach(s => {
      s.y += s.speed;
      if (s.y > canvas.height) { s.y = 0; s.x = Math.random() * canvas.width; }
    });

    // Update Bullets
    for (let i = bullets.length - 1; i >= 0; i--) {
      bullets[i].y -= bullets[i].speed;
      if (bullets[i].y < 0) bullets.splice(i, 1);
    }

    // Spawn & Update Enemies
    spawnEnemy();
    for (let i = enemies.length - 1; i >= 0; i--) {
      const e = enemies[i];
      e.y += e.speed;

      // Check Bullet Collisions
      for (let j = bullets.length - 1; j >= 0; j--) {
        const b = bullets[j];
        if (Math.abs(b.x - e.x) < 24 && Math.abs(b.y - e.y) < 24) {
          createExplosion(e.x, e.y, '#38bdf8');
          player.score += 10;
          enemies.splice(i, 1);
          bullets.splice(j, 1);
          break;
        }
      }

      // Check Player Collision / Invariant Damage Contract
      if (Math.abs(e.x - player.x) < 30 && Math.abs(e.y - player.y) < 30) {
        createExplosion(player.x, player.y, '#f43f5e');
        player.health = Math.max(0, player.health - 20);
        enemies.splice(i, 1);
        const errEl = document.querySelector('[data-lx-error="PLAYER_DESTROYED"]');
        if (player.health <= 0 && errEl) errEl.hidden = false;
      }

      if (e.y > canvas.height) enemies.splice(i, 1);
    }

    // Update Particles
    for (let i = particles.length - 1; i >= 0; i--) {
      const p = particles[i];
      p.x += p.vx; p.y += p.vy; p.life -= 1;
      if (p.life <= 0) particles.splice(i, 1);
    }

    // Update HUD
    const healthEl = document.getElementById('hudHealthVal');
    const scoreEl = document.getElementById('hudScoreVal');
    if (healthEl) healthEl.innerText = player.health + '%';
    if (scoreEl) scoreEl.innerText = player.score;
  }

  function draw() {
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    // Draw Starfield
    ctx.fillStyle = '#ffffff';
    stars.forEach(s => { ctx.fillRect(s.x, s.y, s.size, s.size); });

    // Draw Player Ship (Neon Cyan Shuttle)
    if (player.health > 0) {
      ctx.fillStyle = '#38bdf8';
      ctx.beginPath();
      ctx.moveTo(player.x, player.y - 20);
      ctx.lineTo(player.x - 20, player.y + 15);
      ctx.lineTo(player.x + 20, player.y + 15);
      ctx.closePath();
      ctx.fill();
      ctx.shadowBlur = 15; ctx.shadowColor = '#38bdf8';
    }

    // Draw Bullets (Neon Blue Beams)
    ctx.fillStyle = '#38bdf8';
    bullets.forEach(b => { ctx.fillRect(b.x - 2, b.y - 8, 4, 12); });

    // Draw Enemies (Neon Magenta Aliens)
    ctx.fillStyle = '#f43f5e';
    ctx.shadowBlur = 10; ctx.shadowColor = '#f43f5e';
    enemies.forEach(e => {
      ctx.beginPath();
      ctx.arc(e.x, e.y, 14, 0, Math.PI * 2);
      ctx.fill();
    });

    // Draw Particles
    particles.forEach(p => {
      ctx.fillStyle = p.color;
      ctx.fillRect(p.x, p.y, 3, 3);
    });

    // Draw Game Over Screen
    if (player.health <= 0) {
      ctx.fillStyle = 'rgba(2, 6, 23, 0.85)';
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.font = '24px "Press Start 2P", monospace';
      ctx.fillStyle = '#f43f5e';
      ctx.textAlign = 'center';
      ctx.fillText('GAME OVER', canvas.width / 2, canvas.height / 2 - 20);
      ctx.font = '14px "Inter", sans-serif';
      ctx.fillStyle = '#94a3b8';
      ctx.fillText('Press R to Respawn Starfighter', canvas.width / 2, canvas.height / 2 + 30);
      if (keys['r'] || keys['R']) {
        player.health = 100; player.score = 0; enemies.length = 0; bullets.length = 0;
        const errEl = document.querySelector('[data-lx-error="PLAYER_DESTROYED"]');
        if (errEl) errEl.hidden = true;
      }
    }

    requestAnimationFrame(gameLoop);
  }

  function gameLoop() {
    update();
    draw();
  }

  requestAnimationFrame(gameLoop);
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', lx_GameCanvasRoot);
} else {
  lx_GameCanvasRoot();
}
/* @lx:end */
