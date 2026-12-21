/* Shared controls and top-layer placement for master-data alias editors. */
window.MasterDataAliasEditor = {
    positionPopover(form, anchor) {
        if (form.hidden || !anchor?.isConnected) return;
        const rect = anchor.getBoundingClientRect(), viewport = window.visualViewport;
        const left = (viewport?.offsetLeft || 0) + 12, top = (viewport?.offsetTop || 0) + 12;
        // A stable scrollbar gutter can occupy part of the visual viewport.
        const width = Math.min(viewport?.width || innerWidth, document.body.clientWidth || innerWidth);
        const height = viewport?.height || innerHeight;
        const right = left + width - 24, bottom = top + height - 24;
        form.style.width = `${Math.min(360, width - 24)}px`;
        form.style.maxHeight = `${height - 24}px`;
        const panel = form.getBoundingClientRect();
        const below = bottom - rect.bottom - 6, above = rect.top - top - 6;
        let y = rect.bottom + 6;
        if (panel.height > below && above > below) y = rect.top - panel.height - 6;
        form.style.left = `${Math.max(left, Math.min(rect.left, right - panel.width))}px`;
        form.style.top = `${Math.max(top, Math.min(y, bottom - panel.height))}px`;
    },
    // Uses the accepted_alias_editor macro. The caller owns the draft and persistence.
    create(panel) {
        const find=selector=>panel.querySelector(selector);
        const input=find(".unit-master-alias-entry input"), add=find(".unit-master-alias-entry button");
        const chips=find(".unit-master-alias-chips"), error=find(".unit-master-field-error");
        const closeButton=find("[data-close-names]");
        let session, editing;
        const position=()=>{
            if (session) this.positionPopover(panel,session.anchor);
        };
        function close() {
            const anchor=session?.anchor;
            if (!anchor) return;
            panel.hidePopover();
            anchor.focus({preventScroll:true});
        }
        panel.addEventListener("beforetoggle",event=>{
            if (event.newState!=="closed" || !session) return;
            const previous=session;
            previous.anchor.setAttribute("aria-expanded","false");
            session=null;
            input.value="";
            panel.hidden=true;
            previous.onClose?.();
        });
        function check() {
            const text=input.value.trim();
            const message=text ? session.validate(text,editing) : "";
            add.disabled=!text || !!message || text===session.values()[editing];
            error.textContent=message;
            error.hidden=!message;
            input.setAttribute("aria-invalid",String(!!message));
            position();
        }
        function enter(index) {
            editing=index;
            const {label,values,placeholder}=session;
            input.value=values()[index] || "";
            input.placeholder=placeholder;
            input.setAttribute("aria-label",(index==null?"New ":"Edit ")+label);
            add.textContent=(index==null?"Add ":"Update ")+label;
            check();
            input.focus({preventScroll:true});
            input.select();
        }
        function render() {
            const {values,label,preview}=session;
            chips.replaceChildren();
            values().forEach((text,index)=>{
                const item=document.createElement("span");
                item.className="unit-master-alias-chip";
                const edit=document.createElement("button"), remove=document.createElement("button");
                edit.type=remove.type="button";
                edit.textContent=text;
                edit.setAttribute("aria-label",`Edit ${label} ${text}`);
                edit.onclick=()=>enter(index);
                remove.textContent="×";
                remove.setAttribute("aria-label",`Remove ${label} ${text}`);
                remove.onclick=()=>{
                    session.remove(index);
                    render();
                    enter();
                };
                item.append(edit,remove);
                chips.append(item);
            });
            find(".unit-master-alias-preview").textContent=preview(values());
            position();
        }
        function accept() {
            check();
            if (add.disabled) return;
            session.commit(input.value.trim(),editing);
            render();
            enter();
        }
        input.oninput=e=>{e.stopPropagation();check();};
        add.onclick=accept;
        closeButton.onclick=close;
        panel.onkeydown=e=>{
            if (e.isComposing) return;
            if (e.key==="Escape" || (e.key==="Enter" && e.target===input)) {
                e.preventDefault();
                e.stopPropagation();
                if (e.key==="Escape") close();
                else accept();
            }
        };
        panel.addEventListener("focusout",e=>{
            if (session && e.relatedTarget && !panel.contains(e.relatedTarget)) panel.hidePopover();
        });
        window.masterEditor.listen(window, "resize",position);
        window.masterEditor.listen(window.visualViewport, "resize",position);
        window.masterEditor.listen(window.visualViewport, "scroll",position);
        window.masterEditor.listen(document, "scroll",position,true);
        function open(options) {
            close();
            session=options;
            const {anchor,label,collection,title,help}=options;
            anchor.setAttribute("aria-expanded","true");
            find("h2").textContent=title;
            find(".unit-master-editor-permissions").textContent=help;
            find("legend").textContent="Accepted "+collection;
            find("fieldset > p").textContent=`Enter an ${label} and press Enter to add or update. Select a chip to edit it.`;
            chips.setAttribute("aria-label","Accepted "+collection);
            closeButton.textContent="Close "+collection;
            panel.hidden=false;
            panel.showPopover();
            panel.scrollTop=0;
            render();
            enter(options.index);
        }
        return {open,close};
    },
};
