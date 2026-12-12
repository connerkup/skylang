// craftsman shell — preserved across projection
console.debug("language-x task app client");

/* @lx:owned TaskBoard */
function lx_TaskBoard() {
  const root = document.querySelector('[data-lx-view="TaskBoard"]');
  if (!root) return;
  
  const errorLow = root.querySelector('[data-lx-error="INVALID_PRIORITY_LOW"]');
  const errorHigh = root.querySelector('[data-lx-error="INVALID_PRIORITY_HIGH"]');
  const taskList = document.getElementById('taskList');

  root.addEventListener('click', (ev) => {
    const btn = ev.target.closest('[data-lx-action]');
    if (!btn || !root.contains(btn)) return;

    const action = btn.getAttribute('data-lx-action');
    if (errorLow) errorLow.hidden = true;
    if (errorHigh) errorHigh.hidden = true;

    if (action === 'AddTaskButton') {
      const titleInput = root.querySelector('[name="TaskTitleInput"]');
      const priorityInput = root.querySelector('[name="PrioritySelector"]');
      const title = titleInput ? titleInput.value.trim() : "";
      const priority = priorityInput ? parseInt(priorityInput.value, 10) : 3;

      if (!title) return;

      if (priority < 1) {
        if (errorLow) errorLow.hidden = false;
        return;
      }
      if (priority > 5) {
        if (errorHigh) errorHigh.hidden = false;
        return;
      }

      // Add new task item dynamically
      const item = document.createElement('div');
      item.style.cssText = "padding: 1rem; background: rgba(15, 23, 42, 0.6); border: 1px solid rgba(255,255,255,0.08); border-radius: 10px; display: flex; justify-content: space-between; align-items: center;";
      item.innerHTML = `
        <div>
          <strong style="color: #f8fafc;">${title}</strong>
          <div style="font-size: 0.75rem; color: #38bdf8; margin-top: 0.25rem;">Priority ${priority} • Contract Created</div>
        </div>
        <span style="background: rgba(234, 179, 8, 0.2); color: #facc15; font-size: 0.75rem; font-weight: 600; padding: 0.25rem 0.6rem; border-radius: 9999px; cursor: pointer;" onclick="this.innerText = this.innerText === 'Pending' ? 'Completed' : 'Pending'; this.style.background = this.innerText === 'Completed' ? 'rgba(16, 185, 129, 0.2)' : 'rgba(234, 179, 8, 0.2)'; this.style.color = this.innerText === 'Completed' ? '#34d399' : '#facc15';">Pending</span>
      `;
      taskList.prepend(item);
      if (titleInput) titleInput.value = "";
    }
  });
}
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', lx_TaskBoard);
} else {
  lx_TaskBoard();
}
/* @lx:end */
