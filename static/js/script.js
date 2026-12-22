document.addEventListener("DOMContentLoaded", function () {
    var exchange = document.getElementById("exchange_type");
    if (exchange) {
        var groups = document.querySelectorAll("[data-exchange]");
        var applyExchange = function () {
            groups.forEach(function (group) {
                var visible = group.getAttribute("data-exchange") === exchange.value;
                group.hidden = !visible;
                group.querySelectorAll("input, select").forEach(function (input) {
                    input.disabled = !visible;
                });
            });
        };
        exchange.addEventListener("change", applyExchange);
        applyExchange();
    }

    var checkout = document.getElementById("checkout");
    var duration = document.getElementById("duration");
    if (checkout && duration) {
        var rate = parseFloat(checkout.getAttribute("data-rate"));
        var fee = parseFloat(checkout.getAttribute("data-fee"));
        var rentNode = document.getElementById("rent-amount");
        var totalNode = document.getElementById("total-amount");
        var payNode = document.getElementById("pay-total");
        var format = function (value) {
            return "\u20B9" + value.toFixed(2);
        };
        var updateTotals = function () {
            var count = parseInt(duration.value, 10);
            if (isNaN(count) || count < 1) {
                count = 1;
            }
            var rent = rate * count;
            rentNode.textContent = format(rent);
            totalNode.textContent = format(rent + fee);
            payNode.textContent = format(rent + fee);
        };
        duration.addEventListener("input", updateTotals);
        updateTotals();
    }

    document.querySelectorAll("form[data-confirm]").forEach(function (form) {
        form.addEventListener("submit", function (event) {
            if (!window.confirm(form.getAttribute("data-confirm"))) {
                event.preventDefault();
            }
        });
    });

    var toggle = document.querySelector(".nav-toggle");
    var nav = document.getElementById("nav");
    if (toggle && nav) {
        toggle.addEventListener("click", function () {
            var open = nav.classList.toggle("open");
            toggle.setAttribute("aria-expanded", open ? "true" : "false");
        });
    }

    document.querySelectorAll(".flash-success").forEach(function (node) {
        setTimeout(function () {
            node.style.opacity = "0";
            setTimeout(function () {
                node.remove();
            }, 400);
        }, 4500);
    });

    // Client-side quick filter pills on Explore/Search page
    var filterPills = document.querySelectorAll("[data-filter-type]");
    if (filterPills.length) {
        var cards = document.querySelectorAll(".item-card[data-type]");
        filterPills.forEach(function (pill) {
            pill.addEventListener("click", function () {
                filterPills.forEach(function (p) { p.classList.remove("active"); });
                pill.classList.add("active");
                var target = pill.getAttribute("data-filter-type");
                cards.forEach(function (card) {
                    card.style.display = (target === "all" || card.getAttribute("data-type") === target) ? "" : "none";
                });
            });
        });
    }

    // Live image preview on Add/Edit Item
    var imageInput = document.getElementById("image");
    var previewImg = document.getElementById("image-preview");
    if (imageInput && previewImg) {
        imageInput.addEventListener("change", function () {
            var file = imageInput.files && imageInput.files[0];
            if (file) {
                previewImg.src = URL.createObjectURL(file);
                previewImg.hidden = false;
            }
        });
    }
});
