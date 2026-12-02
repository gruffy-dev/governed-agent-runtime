import {ApiClient} from "./api_client.mjs";
import {ConversationJobStream} from "./conversation_job_stream.mjs";
import {InvocationActivity} from "./invocation_activity.mjs";

export class WorkspaceController {
    #client;
    #pilot;
    #epoch = 0;
    #signedIn = false;
    #busy = false;
    #streamController = null;
    #jobId = null;
    #stopping = false;
    #pendingSubmission = null;
    #operation = null;
    #workspace = null;
    #skillsOpen = false;
    #skillSequence = 0;
    #skillQueue = [];
    #skillPending = null;
    #skillRequest = null;
    #catalogueRequest = null;
    #conversation = null;
    #conversations = [];
    #messages = [];
    #renderSequence = 0;
    #activityTimer = null;
    #activitySkills = null;
    #activityStage = null;
    constructor(root) {
        /**
         * Initialise a browser-only workspace with no persistent token or chat state.
         * :param root: Mounted Dash root containing only public backend configuration.
         */
        this.#client = new ApiClient(root.dataset.backendUrl);
        this.#pilot = root.dataset.authMode !== "oidc";
        if (this.#pilot) {
            const input = document.createElement("input");
            Object.assign(input, {id: "pilot-token", type: "password", className: "form-control", autocomplete: "off", spellcheck: false});
            input.setAttribute("aria-describedby", "sign-in-error");
            document.getElementById("token-input-slot").append(input);
            document.getElementById("sign-in-form").addEventListener("submit", event => {event.preventDefault(); this.#signIn();});
            document.getElementById("sign-out").addEventListener("click", () => this.#signOut());
        }
        window.mosaicConversationAction = id => {
            if (id === undefined) this.#newConversation();
            else if (this.#conversations.some(conversation => conversation.id === id)) this.#loadConversation(id);
        };
        window.mosaicSkillAction = (id, value) => this.#skillControl(id, value);
        window.mosaicSkillState = state => this.#acceptSkillState(state);
        window.mosaicCatalogueRequest = request => this.#loadCatalogue(request);
        window.mosaicComposerAction = (id, prompt) => {
            if (id === "send-message") this.#submit(prompt);
            else if (id === "stop-stream") this.#stopJob();
        };
        window.mosaicTranscript = result => {
            if (!this.#signedIn || this.#streamController || result?.sequence !== this.#renderSequence) return;
            this.#props("message-transcript", {children: result.children});
            this.#scrollMessages();
        };
        document.addEventListener("keydown", event => this.#key(event));
        for (const side of ["history", "skills"]) this.#resize(side);
        this.#bootstrap();
    }
    static start() {
        /**
         * Mount once after Dash has rendered its shell and public set_props API.
         */
        const mount = () => {
            const root = document.getElementById("mosaic-root");
            const signInControl = root?.dataset.authMode === "oidc" ? "sign-in-error" : "token-input-slot";
            if (!root || !window.dash_clientside?.set_props || !document.getElementById(signInControl)) return false;
            if (!root.dataset.mounted) {root.dataset.mounted = "true"; new WorkspaceController(root);}
            return true;
        };
        if (!mount()) {
            const observer = new MutationObserver(() => {if (mount()) observer.disconnect();});
            observer.observe(document.documentElement, {childList: true, subtree: true});
        }
    }
    #props(id, props) {
        /**
         * Update a Dash component locally without a server callback or credential store.
         * :param id: Existing component identifier.
         * :param props: Safe UI properties to update through Dash's supported API.
         */
        window.dash_clientside.set_props(id, props);
    }
    #element(type, props, namespace = "dash_html_components") {
        /**
         * Build a local Dash component description for Bootstrap and Markdown content.
         * :param type: Supported Dash component type.
         * :param props: Safe component properties; text is never interpolated as HTML.
         * :param namespace: Installed Dash component namespace.
         * :return: Dash-renderable component description.
         */
        return {namespace, type, props};
    }
    async #bootstrap() {
        /**
         * Restore cookie identity if valid, always opening a fresh conversation.
         */
        const epoch = this.#epoch;
        this.#busy = true;
        this.#controls();
        try {
            const workspace = await this.#client.request("/api/v1/workspace");
            if (epoch !== this.#epoch) return;
            await this.#enter(workspace, epoch);
        } catch (error) {
            if (epoch === this.#epoch) {
                if (this.#signedIn) this.#failure(error);
                else if (!this.#pilot && error.code === "gateway_access_rejected") this.#loginError(this.#errorMessage(error));
                else if (error.status !== 401) this.#loginError(this.#errorMessage({message: "The backend is unavailable. Check the connection and try again.", correlationId: error.correlationId}));
            }
        } finally {
            if (epoch === this.#epoch) {this.#busy = false; this.#controls();}
        }
    }
    async #signIn() {
        /**
         * Exchange a transient native input token directly with the public backend.
         */
        if (this.#busy) return;
        const input = document.getElementById("pilot-token");
        let token = input.value.trim();
        input.value = "";
        if (!token) {this.#loginError("Enter the access token provided by your administrator."); return;}
        const epoch = ++this.#epoch;
        this.#busy = true;
        this.#props("sign-in-error", {is_open: false});
        this.#controls();
        try {
            await this.#client.request("/api/v1/auth/token", {method: "POST", body: {token}});
            token = "";
            if (epoch !== this.#epoch) return;
            const workspace = await this.#client.request("/api/v1/workspace");
            if (epoch === this.#epoch) await this.#enter(workspace, epoch);
        } catch (error) {
            if (epoch === this.#epoch) {
                if (this.#signedIn) this.#failure(error);
                else this.#loginError(this.#errorMessage(error));
            }
        } finally {
            token = "";
            if (epoch === this.#epoch) {this.#busy = false; this.#controls();}
        }
    }
    async #enter(workspace, epoch) {
        /**
         * Load an authenticated workspace with an unsaved blank chat, never resuming history.
         * :param workspace: Safe owner and assigned Skill metadata from the backend.
         * :param epoch: Sign-in generation preventing previous-user responses appearing.
         */
        this.#workspace = workspace;
        this.#signedIn = true;
        if (this.#pilot) {
            this.#props("user-label", {children: workspace.user_id});
            this.#props("sign-out", {style: {display: "inline-block"}});
        }
        this.#props("mosaic-root", {"data-signed-in": "true", "data-workspace-view": "chat"});
        this.#renderSkills();
        this.#select(null);
        await this.#refreshHistory(epoch);
    }
    async #signOut() {
        /**
         * Clear the cookie and all visible identity/history, guarding late responses.
         */
        ++this.#epoch;
        this.#reset();
        this.#busy = true;
        this.#controls();
        try {await this.#client.request("/api/v1/auth/logout", {method: "POST"});}
        catch (error) {this.#loginError(this.#errorMessage({message: "Sign-out could not be confirmed. Retry Sign out before using another account.", correlationId: error.correlationId})); this.#props("sign-out", {style: {display: "inline-block"}});}
        finally {this.#busy = false; this.#controls();}
    }
    #reset() {
        /**
         * Remove previous-user data from memory and the UI without browser storage.
         */
        this.#clearActivity();
        this.#operation?.abort();
        this.#streamController?.abort();
        this.#signedIn = false;
        this.#workspace = this.#conversation = null;
        this.#closeSkillEditor();
        this.#loadCatalogue(null);
        this.#props("saved-skill-view", {data: null});
        this.#props("mosaic-root", {"data-signed-in": "false", "data-workspace-view": "chat"});
        this.#conversations = this.#messages = [];
        ++this.#renderSequence;
        this.#props("transcript-render-request", {data: null});
        this.#props("transcript-render-result", {data: null});
        this.#props("conversation-row-ids", {data: []});
        this.#props("conversation-sidebar-view", {data: null});
        this.#streamController = this.#operation = null;
        this.#jobId = this.#pendingSubmission = null;
        this.#stopping = false;
        if (this.#pilot) {
            document.getElementById("pilot-token").value = "";
            this.#props("user-label", {children: ""});
            this.#props("sign-out", {style: {display: "none"}});
        }
        this.#props("message-input", {value: ""});
        this.#props("message-transcript", {children: ""});
        this.#props("workspace-alert", {is_open: false});
    }
    async #newConversation() {
        /**
         * Open an unsaved blank chat without switching away from an active stream.
         */
        if (this.#busy || this.#isSavingSkills() || this.#streamController || !this.#signedIn) return;
        const epoch = this.#epoch;
        this.#busy = true;
        this.#controls();
        try {
            const workspace = await this.#client.request("/api/v1/workspace");
            if (epoch !== this.#epoch) return;
            this.#workspace = workspace;
            this.#renderSkills();
            this.#select(null);
            await this.#refreshHistory(epoch);
        } catch (error) {if (epoch === this.#epoch) this.#failure(error);}
        finally {if (epoch === this.#epoch) {this.#busy = false; this.#controls();}}
    }
    async #loadConversation(id) {
        /**
         * Load saved history and attach to an active job if one exists.
         * :param id: Conversation selected from this user's server-owned history list.
         */
        if (this.#busy || this.#isSavingSkills() || this.#streamController || !this.#signedIn) return;
        const epoch = this.#epoch;
        this.#busy = true;
        this.#operation = new AbortController();
        this.#controls();
        let detail;
        try {
            detail = await this.#client.request("/api/v1/conversations/" + encodeURIComponent(id), {signal: this.#operation.signal});
            if (epoch === this.#epoch) this.#select(detail);
        } catch (error) {if (epoch === this.#epoch) this.#failure(error);}
        finally {if (epoch === this.#epoch) {this.#busy = false; this.#operation = null; this.#controls();}}
        if (epoch === this.#epoch && ConversationJobStream.isActive(detail?.latest_job)) {
            await this.#followJob(id, detail.latest_job, epoch);
        }
    }
    #select(detail) {
        /**
         * Display owned persisted messages and the backend's continuation permission.
         * :param detail: Public conversation detail, or null for an unsaved blank chat.
         */
        this.#conversation = detail;
        this.#messages = (detail?.messages || []).map(message => ({id: message.message_id, role: message.role, text: message.text}));
        this.#props("message-input", {value: ""});
        this.#props("conversation-title", {children: detail?.title || "New conversation"});
        const warning = detail?.is_interrupted
            ? "Interrupted — this conversation cannot continue. Saved history is available. Start a new conversation."
            : detail?.can_continue === false
                ? "A response is still running. Reopen this conversation to reconnect."
                : detail?.latest_job?.status === "failed"
                    ? "The last response failed. You can send another message."
                    : detail?.latest_job?.status === "cancelled" ? "Response stopped. You can send another message." : "";
        this.#props("workspace-alert", {is_open: Boolean(warning), color: "warning", children: warning});
        this.#renderMessages();
        this.#controls();
    }
    async #submit(prompt) {
        /**
         * Save a blank chat on first send and submit the message as a background job.
         * :param prompt: Text held in the browser's Dash composer.
         */
        if (this.#busy || this.#isSavingSkills() || this.#streamController || !this.#signedIn || this.#conversation?.can_continue === false) return;
        const text = (prompt || "").trim();
        if (!text) return;
        const epoch = this.#epoch;
        const controller = new AbortController();
        this.#operation = controller;
        this.#busy = true;
        this.#controls();
        let job;
        let id;
        try {
            if (!this.#conversation) {
                const detail = await this.#client.request("/api/v1/conversations", {method: "POST", body: {}, signal: controller.signal});
                if (epoch !== this.#epoch) return;
                this.#conversation = detail;
            }
            id = this.#conversation.conversation_id;
            if (this.#pendingSubmission?.id !== id || this.#pendingSubmission.text !== text) {
                this.#pendingSubmission = {id, text, key: crypto.randomUUID()};
            }
            job = await this.#client.request("/api/v1/conversations/" + encodeURIComponent(id) + "/jobs", {
                method: "POST", body: {text}, signal: controller.signal, submissionKey: this.#pendingSubmission.key,
            });
            if (epoch !== this.#epoch) return;
            this.#pendingSubmission = null;
            this.#props("message-input", {value: ""});
            if (ConversationJobStream.isActive(job)) this.#messages.push({role: "user", text});
        } catch (error) {
            if (epoch === this.#epoch) this.#failure(error);
        } finally {
            if (epoch === this.#epoch) {this.#operation = null; this.#busy = false; this.#controls();}
        }
        if (job && epoch === this.#epoch) await this.#followJob(id, job, epoch);
    }
    async #followJob(id, job, epoch) {
        /**
         * Attach to an owned job, then reload the saved history for its outcome.
         * :param id: Conversation being viewed.
         * :param job: Current job ID and status.
         * :param epoch: Identity generation guarding late responses.
         */
        const controller = new AbortController();
        this.#streamController = controller;
        this.#jobId = job.job_id;
        this.#stopping = job.status === "stopping";
        this.#props("workspace-alert", {is_open: false});
        let failure = null;
        try {
            if (ConversationJobStream.isActive(job)) {
                const answer = {role: "assistant", text: ""};
                this.#messages.push(answer);
                this.#startActivity(controller);
                this.#renderMessages();
                this.#controls();
                const current = () => epoch === this.#epoch && this.#streamController === controller;
                const activity = new InvocationActivity(this.#workspace?.skills || [], view => {
                    if (current()) this.#renderActivity(view);
                });
                const outcome = await ConversationJobStream.follow(this.#client, job.job_id, controller.signal, text => {
                    if (!current()) return;
                    activity.writing();
                    answer.text = text;
                    this.#renderMessages();
                }, event => {
                    if (!current()) return;
                    activity.accept(event);
                    if (event.id && event.content?.role === "model" && event.content?.parts?.some(part => part.text)) {
                        this.#messages = this.#messages.filter(message => message.id !== event.id);
                    }
                });
                if (outcome.job.status === "failed") failure = outcome.failure;
                if (ConversationJobStream.isActive(outcome.job)) {
                    failure = new Error("The response is still running. Reopen this conversation to reconnect.");
                }
            }
        } catch (error) {
            if (!controller.signal.aborted) failure = error;
        } finally {
            if (this.#streamController === controller) this.#clearActivity();
        }
        if (epoch !== this.#epoch) return;
        this.#streamController = null;
        this.#jobId = null;
        this.#stopping = false;
        this.#busy = true;
        this.#controls();
        if (failure?.status === 401) {this.#failure(failure); return;}
        try {
            const detail = await this.#client.request("/api/v1/conversations/" + encodeURIComponent(id));
            if (epoch !== this.#epoch) return;
            this.#select(detail);
            await this.#refreshHistory(epoch);
            const workspace = await this.#client.request("/api/v1/workspace");
            if (epoch === this.#epoch) {this.#workspace = workspace; this.#renderSkills();}
        } catch (error) {
            if (epoch === this.#epoch) {
                this.#conversation.can_continue = false;
                failure = error;
            }
        } finally {
            if (epoch === this.#epoch) {
                this.#busy = false;
                if (failure) this.#failure(failure);
                this.#controls();
            }
        }
    }
    async #stopJob() {
        /**
         * Ask the backend to stop the job while keeping its event subscription open.
         */
        const jobId = this.#jobId;
        if (!jobId || this.#stopping) return;
        const epoch = this.#epoch;
        this.#stopping = true;
        this.#controls();
        try {
            await this.#client.request(ConversationJobStream.path(jobId) + "/stop", {
                method: "POST", signal: this.#streamController.signal,
            });
        } catch (error) {
            if (epoch !== this.#epoch || this.#jobId !== jobId) return;
            this.#stopping = false;
            this.#failure(error);
            this.#controls();
        }
    }
    #startActivity(controller) {
        /**
         * Show elapsed waiting time without inventing model or tool activity.
         * :param controller: Current stream controller guarding stale timer callbacks.
         */
        this.#clearActivity();
        const started = performance.now();
        this.#props("invocation-activity", {style: {display: "flex"}});
        this.#renderActivity({skills: [], operation: "Waiting for a response", platform: null});
        const tick = () => {
            if (this.#streamController !== controller) return;
            const seconds = Math.floor((performance.now() - started) / 1000);
            this.#props("invocation-elapsed", {children: seconds < 60 ? `${seconds}s elapsed` : `${Math.floor(seconds / 60)}m ${seconds % 60}s elapsed`});
        };
        tick();
        this.#activityTimer = setInterval(tick, 1000);
    }
    #clearActivity() {
        /**
         * Remove transient activity and stop its timer on every terminal or identity path.
         */
        if (this.#activityTimer !== null) clearInterval(this.#activityTimer);
        this.#activityTimer = null;
        this.#activitySkills = this.#activityStage = null;
        this.#props("invocation-activity", {style: {display: "none"}});
        this.#props("invocation-stage", {children: ""});
        this.#props("invocation-skill-view", {data: null});
        this.#props("invocation-elapsed", {children: ""});
    }
    #renderActivity(view) {
        /**
         * Render approved Skill titles and semantic operations as plain text.
         * :param view: Bounded activity projection with no provider addresses or payloads.
         */
        const stage = [view.platform, view.operation].filter(Boolean).join(" · ");
        if (stage !== this.#activityStage) {
            this.#activityStage = stage;
            this.#props("invocation-stage", {children: stage});
        }
        const skills = view.skills;
        const selection = JSON.stringify(skills);
        if (selection === this.#activitySkills) return;
        this.#activitySkills = selection;
        this.#props("invocation-skill-view", {data: skills});
    }
    async #refreshHistory(epoch) {
        /**
         * Refresh only the authenticated user's public conversation summaries.
         * :param epoch: Current identity generation; stale responses are discarded.
         */
        const result = await this.#client.request("/api/v1/conversations");
        if (epoch !== this.#epoch) return;
        this.#conversations = result.conversations
            .sort((left, right) => right.last_activity_at.localeCompare(left.last_activity_at))
            .map(conversation => ({
                id: conversation.conversation_id,
                title: conversation.title,
                lastActivity: conversation.last_activity_at,
                interrupted: conversation.is_interrupted,
            }));
        this.#publishSidebarView();
        this.#props("conversation-row-ids", {data: this.#conversations.map(conversation => conversation.id)});
    }
    #publishSidebarView() {
        /**
         * Provide conversation display data to Dash's browser callback.
         */
        if (!this.#signedIn) return;
        this.#props("conversation-sidebar-view", {data: {
            conversations: this.#conversations,
            active: this.#conversation?.conversation_id ?? null,
            disabled: this.#busy || this.#isSavingSkills() || Boolean(this.#streamController),
        }});
    }
    #renderMessages() {
        /**
         * Render safe native Dash Markdown; keep ADK metadata and thought parts hidden.
         */
        const sequence = ++this.#renderSequence;
        const children = this.#messages.map(message => this.#element("Div", {className: "message message-" + message.role, children: [this.#element("Div", {className: "message-label", children: message.role === "user" ? "You" : "MOSAIC"}), message.role === "user" ? this.#element("Div", {className: "message-body", children: message.text}) : message.text ? this.#element("Markdown", {className: "message-body", children: message.text, dangerously_allow_html: false, link_target: "_blank", mathjax: false, highlight_config: {theme: "light"}}, "dash_core_components") : this.#element("Div", {className: "message-body", children: ""})]}));
        this.#props("message-transcript", {children});
        this.#scrollMessages();
        if (!this.#streamController && this.#messages.some(message => message.role === "assistant" && /\bmermaid\b|(?:^|\n) {0,3}(?:`{3,}|~{3,})/i.test(message.text))) {
            this.#props("transcript-render-request", {data: {sequence, messages: this.#messages.map(message => ({role: message.role, text: message.text}))}});
        }
    }
    #scrollMessages() {
        /**
         * Preserve transcript scrolling and apply safe link attributes after Dash renders.
         */
        const scroller = document.getElementById("messages");
        const atBottom = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 100;
        requestAnimationFrame(() => {
            if (atBottom) scroller.scrollTop = scroller.scrollHeight;
            for (const link of scroller.querySelectorAll("a")) link.rel = "noopener noreferrer";
        });
    }
    #renderSkills() {
        const workspace = this.#workspace;
        this.#props("saved-skill-view", {data: workspace ? {
            skills: workspace.skills, withdrawn_skill_ids: workspace.withdrawn_skill_ids,
        } : null});
    }
    #showWorkspaceView(view) {
        this.#props("mosaic-root", {"data-workspace-view": view});
        if (view === "skills") {
            this.#skillsOpen = true;
            this.#sendSkillEvent("open");
        } else if (this.#skillsOpen) {
            this.#sendSkillEvent("hide");
        }
    }
    async #loadCatalogue(request) {
        /**
         * Fetch the requested page with the signed-in browser cookie.
         * :param request Page request generated by the Dash Catalogue controls.
         */
        this.#catalogueRequest?.abort();
        this.#catalogueRequest = null;
        if (!request || !this.#signedIn) {
            this.#props("catalogue-result", {data: null});
            return;
        }
        const controller = new AbortController();
        this.#catalogueRequest = controller;
        try {
            const data = await this.#client.request("/api/v1/catalogue?" + new URLSearchParams(request.params), {
                signal: controller.signal,
            });
            if (!controller.signal.aborted) this.#props("catalogue-result", {data: {request, data}});
        } catch (error) {
            if (controller.signal.aborted) return;
            if (error.status === 401) this.#failure(error);
            else this.#props("catalogue-result", {data: {
                request, error: this.#errorMessage(error.status === 404
                    ? {message: "Catalogue is unavailable on this backend.", correlationId: error.correlationId}
                    : error),
            }});
        }
    }
    #sendSkillEvent(action, value) {
        this.#skillQueue.push({sequence: ++this.#skillSequence, epoch: this.#epoch, action, value});
        this.#dispatchSkillEvent();
    }
    #dispatchSkillEvent() {
        // Wait for Dash to apply each action before dispatching the next one.
        if (this.#skillPending || !this.#skillQueue.length) return;
        this.#skillPending = this.#skillQueue.shift();
        this.#props("skill-editor-event", {data: this.#skillPending});
    }
    #acceptSkillState(state) {
        const pending = this.#skillPending;
        if (!pending || pending.sequence !== state?.sequence) return;
        this.#skillPending = null;
        if (pending.epoch === this.#epoch && this.#skillsOpen) this.#syncSkillRequest(state.request);
        this.#dispatchSkillEvent();
    }
    #syncSkillRequest(command) {
        if (this.#skillRequest?.id === command?.id) return;
        const wasSaving = this.#isSavingSkills();
        this.#skillRequest?.controller.abort();
        this.#skillRequest = command ? {id: command.id, kind: command.kind, controller: new AbortController()} : null;
        if (wasSaving !== this.#isSavingSkills()) this.#controls();
        if (command) this.#runSkillRequest(command, this.#skillRequest.controller.signal);
    }
    async #runSkillRequest(command, signal) {
        const {kind, id} = command;
        try {
            let data;
            if (kind === "workspace" || kind === "save" || kind === "conflict") {
                const options = kind === "save" ? {method: "POST", body: command.body, signal} : {signal};
                const workspace = await this.#client.request(kind === "save" ? "/api/v1/workspace/skills" : "/api/v1/workspace", options);
                if (signal.aborted) return;
                this.#workspace = workspace;
                this.#renderSkills();
                data = {version: workspace.version, skills: workspace.skills, withdrawn_skill_ids: workspace.withdrawn_skill_ids};
            } else if (kind === "catalogue") {
                data = await this.#client.request("/api/v1/skills/catalogue?" + new URLSearchParams(command.params), {signal});
            } else if (kind === "check" || kind === "bulk") {
                data = await this.#fetchFunctionSkills(command, signal);
            } else {
                throw new Error("Could not load Skills. Try again.");
            }
            if (!signal.aborted) this.#sendSkillEvent("result", {id, data});
        } catch (error) {
            if (signal.aborted) return;
            if (error.status === 401) {
                this.#failure(error);
                return;
            }
            const reference = error.correlationId;
            this.#sendSkillEvent("result", {
                id, error: this.#errorMessage(error), status: error.status,
                reference: typeof reference === "string" && /^[0-9a-f-]{36}$/i.test(reference) ? reference : null,
            });
        }
    }
    async #fetchFunctionSkills(command, signal) {
        const params = new URLSearchParams(command.params);
        const candidates = new Map(command.page?.items.map(skill => [skill.skill_id, skill]));
        let offset = command.page ? command.page.next_offset : 0;
        while (offset != null) {
            params.set("offset", offset);
            const page = await this.#client.request("/api/v1/skills/catalogue?" + params, {signal});
            if (signal.aborted) return [];
            for (const skill of page.items) candidates.set(skill.skill_id, skill);
            if (page.next_offset != null && page.next_offset <= offset) {
                throw new Error("Could not load all Skills in this function. Try again.");
            }
            offset = page.next_offset;
        }
        return [...candidates.values()];
    }
    #closeSkillEditor() {
        this.#skillsOpen = false;
        this.#skillQueue = [];
        this.#skillRequest?.controller.abort();
        this.#skillRequest = null;
        this.#sendSkillEvent("reset");
        this.#props("skill-search", {value: ""});
    }
    #isSavingSkills() {
        return ["save", "conflict"].includes(this.#skillRequest?.kind);
    }
    #controls() {
        /**
         * Prevent simultaneous sends or conversation switches while a stream is active.
         */
        const streaming = Boolean(this.#streamController);
        const blocked = this.#busy || streaming || this.#isSavingSkills();
        if (this.#pilot) this.#props("sign-in", {disabled: this.#busy});
        this.#props("skill-workspace-busy", {data: this.#busy});
        this.#props("new-conversation", {disabled: blocked || !this.#signedIn});
        this.#props("send-message", {disabled: blocked || !this.#signedIn || this.#conversation?.can_continue === false});
        this.#props("message-input", {disabled: blocked || !this.#signedIn || this.#conversation?.can_continue === false});
        this.#props("stop-stream", {style: {display: streaming ? "inline-block" : "none"}, disabled: !this.#jobId || this.#stopping});
        this.#props("conversation-state", {children: streaming ? (this.#stopping ? "Stopping…" : "Responding") : this.#conversation?.is_interrupted ? "Interrupted" : this.#conversation?.can_continue === false ? "Unavailable" : "Ready", color: streaming ? "secondary" : this.#conversation?.can_continue === false ? "warning" : "success"});
        this.#publishSidebarView();
    }
    #failure(error) {
        /**
         * Show safe failure guidance and remove previous-user content on authentication loss.
         * :param error: Safe client error; raw provider exception data is never rendered.
         */
        if (error.status === 401) {++this.#epoch; this.#reset(); this.#busy = false; this.#loginError(this.#errorMessage(error)); this.#controls();}
        else this.#props("workspace-alert", {is_open: true, color: "warning", children: this.#errorMessage(error)});
    }
    #errorMessage(error) {
        /**
         * Append a server-generated UUID reference to safe guidance, never raw diagnostics.
         * :param error: Safe client failure with an optional response correlation ID.
         * :return: Plain display text, unchanged when no valid reference is available.
         */
        const message = error.message || "The backend is unavailable. Check the connection and try again.";
        const reference = error.correlationId;
        return typeof reference === "string" && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(reference)
            ? `${message} Reference: ${reference}` : message;
    }
    #loginError(message) {
        /**
         * Display non-sensitive sign-in guidance without echoing entered credentials.
         * :param message: Safe fixed client error guidance.
         */
        this.#props("sign-in-error", {is_open: true, children: message});
    }
    #skillControl(id, value) {
        /**
         * Handle component events dispatched by the Dash clientside callback.
         * :param id: ID of the Skills control.
         * :param value: Current value for the search input.
         */
        if (!this.#signedIn) return;
        if (id === "show-chat") this.#showWorkspaceView("chat");
        else if (id === "show-skill-browser") this.#showWorkspaceView("skills");
        else if (id === "show-catalogue") this.#showWorkspaceView("catalogue");
        else if (!this.#busy) this.#sendSkillEvent(id, value);
    }
    #key(event) {
        /**
         * Support Enter-to-send in the multiline composer.
         * :param event: Browser keyboard event.
         */
        if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
        if (event.target.id === "message-input") {
            event.preventDefault();
            document.getElementById("send-message").click();
        }
    }
    #resize(side) {
        /**
         * Add bounded pointer and keyboard resizing without external storage.
         * :param side: Side panel whose CSS width is updated.
         */
        const handle = document.getElementById(side + "-resizer");
        const panel = document.getElementById(side + "-panel");
        const minimum = side === "history" ? 200 : 220;
        const maximum = side === "history" ? 380 : 420;
        const update = width => {
            const value = Math.max(minimum, Math.min(maximum, width));
            document.documentElement.style.setProperty("--" + side + "-width", value + "px");
            handle.setAttribute("aria-valuenow", String(value));
        };
        handle.addEventListener("pointerdown", event => {
            const start = event.clientX;
            const width = panel.getBoundingClientRect().width;
            handle.setPointerCapture(event.pointerId);
            document.body.classList.add("resize-active");
            const move = current => update(width + (current.clientX - start) * (side === "history" ? 1 : -1));
            const stop = () => {handle.removeEventListener("pointermove", move); document.body.classList.remove("resize-active");};
            handle.addEventListener("pointermove", move);
            handle.addEventListener("pointerup", stop, {once: true});
            handle.addEventListener("pointercancel", stop, {once: true});
        });
        handle.addEventListener("keydown", event => {
            if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
            event.preventDefault();
            update(panel.getBoundingClientRect().width + (event.key === "ArrowRight" ? 15 : -15) * (side === "history" ? 1 : -1));
        });
    }
}

if (typeof document !== "undefined") WorkspaceController.start();
