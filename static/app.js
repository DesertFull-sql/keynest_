// KeyNest: модальные окна, показ секретов и подтверждение удаления.
// Всё на чистом JavaScript, без библиотек.

function todo() {
  alert("В разработке");
}

document.querySelectorAll("[data-todo]").forEach(function (element) {
  element.addEventListener("click", function (event) {
    event.preventDefault();
    todo();
  });
});

// Запоминаем, откуда открыли окно, чтобы вернуть туда фокус.
var lastFocused = null;

function focusables(modal) {
  return modal.querySelectorAll(
    "a[href], button:not([disabled]), input, textarea"
  );
}

function openModal(name) {
  var modal = document.getElementById("modal-" + name);
  if (!modal) {
    return;
  }
  // Сохраняем только элемент вне модальных окон, иначе вернём фокус внутрь окна.
  if (document.activeElement && !document.activeElement.closest(".modal")) {
    lastFocused = document.activeElement;
  }
  modal.hidden = false;
  document.body.style.overflow = "hidden";
  // Фон под окном делаем инертным: Tab и скринридер не уходят в страницу.
  document.querySelectorAll("header, main, footer").forEach(function (el) {
    el.inert = true;
  });
  var field = modal.querySelector("input");
  if (field) {
    field.focus();
  }
}

function closeModal(modal) {
  if (!modal) {
    return;
  }
  modal.hidden = true;
  // Прокрутку возвращаем, только если не осталось открытых окон.
  var stillOpen = document.querySelector(".modal:not([hidden])");
  document.body.style.overflow = stillOpen ? "hidden" : "";
  // Закрыли последнее окно — возвращаем страницу в обычное состояние.
  if (!stillOpen) {
    document.querySelectorAll("header, main, footer").forEach(function (el) {
      el.inert = false;
    });
  }
  // Когда закрыли последнее окно, возвращаем фокус на кнопку-открывашку.
  if (
    !stillOpen &&
    lastFocused &&
    document.contains(lastFocused) &&
    !lastFocused.closest(".modal[hidden]")
  ) {
    lastFocused.focus();
    lastFocused = null;
  }
}

document.querySelectorAll("[data-open-modal]").forEach(function (button) {
  button.addEventListener("click", function (event) {
    event.preventDefault();
    openModal(button.getAttribute("data-open-modal"));
  });
});

document.querySelectorAll("[data-close-modal]").forEach(function (button) {
  button.addEventListener("click", function () {
    closeModal(button.closest(".modal"));
  });
});

// Клик по затемнённому фону тоже закрывает окно.
document.querySelectorAll(".modal").forEach(function (modal) {
  modal.addEventListener("click", function (event) {
    if (event.target === modal) {
      closeModal(modal);
    }
  });
});

// Tab и Shift+Tab ходят по кругу внутри окна и не выпускают фокус наружу.
document.querySelectorAll(".modal").forEach(function (modal) {
  modal.addEventListener("keydown", function (event) {
    if (event.key !== "Tab") {
      return;
    }
    var items = focusables(modal);
    if (!items.length) {
      return;
    }
    var first = items[0];
    var last = items[items.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  });
});

document.addEventListener("keydown", function (event) {
  if (event.key !== "Escape") {
    return;
  }
  document.querySelectorAll(".modal").forEach(function (modal) {
    if (!modal.hidden) {
      closeModal(modal);
    }
  });
});

// Кнопки "Показать" и "Скрыть" в таблице профиля.
document.querySelectorAll(".js-reveal").forEach(function (button) {
  button.addEventListener("click", function () {
    var id = button.getAttribute("data-id");
    var cell = document.getElementById("secret-value-" + id);
    if (!cell) {
      return;
    }
    if (button.getAttribute("data-shown") === "1") {
      cell.textContent = "••••••";
      button.textContent = "Показать";
      button.setAttribute("data-shown", "0");
      return;
    }
    fetch("/secrets/" + id + "/reveal")
      .then(function (response) {
        // Сессия истекла — сервер перенаправил на главную, а не отдал JSON.
        if (response.redirected) {
          window.location.href = "/";
          return null;
        }
        if (!response.ok) {
          throw new Error("bad response");
        }
        return response.json();
      })
      .then(function (data) {
        // null значит, что мы уже уходим на главную, показывать нечего.
        if (!data) {
          return;
        }
        cell.textContent = data.value;
        button.textContent = "Скрыть";
        button.setAttribute("data-shown", "1");
      })
      .catch(function () {
        alert("Не удалось получить секрет");
      });
  });
});
